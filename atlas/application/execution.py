"""执行用例（M03 / W03）：队列租约、心跳、栅栏提交、重任务槽位与回收分支。

设计依据 Atlas-02 §3.1/§3.2；决策见 ADR-0006。
事务纪律与 W02/W05 一致：本服务负责 commit/rollback；仓储只 add/flush。
领取事务极短（仅数据库行操作）；外部调用（模型、工具、审批外发）绝不持有事务。
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import timedelta

from sqlalchemy.orm import Session

from atlas.application.task import TaskError
from atlas.domain.policy import OperationState
from atlas.domain.task import TaskStatus, internal_transition
from atlas.ports.auth import Clock
from atlas.ports.execution import HeavySlotRepository, LeaseClaim
from atlas.ports.operations import OperationRepository
from atlas.ports.task import (
    RunRecord,
    RunRepository,
    TaskEventRepository,
    TaskRecord,
    TaskRepository,
)

#: 租约与心跳参数（Atlas-02 §3.2 第 1 条冻结：心跳 15 秒、租约 60 秒、回收扫描 15 秒）
LEASE_SECONDS = 60
HEARTBEAT_SECONDS = 15
RECLAIM_SCAN_SECONDS = 15
#: 重任务槽位不可用时的延迟排队秒数（§3.2 第 2 条：禁止忙等）
SLOT_RETRY_DELAY_SECONDS = 30
#: 重任务槽位名（浏览器与编译共享；§3.2 第 2 条）
HEAVY_SLOT_NAME = "heavy"
#: 当前图版本（注册表见 atlas/graphs/registry.py；旧图兼容见 ADR-0006）
GRAPH_VERSION = "w03-1"
#: W02 遗留占位图版本（TaskService 预建 run 行的历史值；从未注册构建器）
LEGACY_PLACEHOLDER_VERSION = "w02-mock"


class LeaseLostError(TaskError):
    """租约丢失：run_id/epoch/持有者不匹配或租约已过期，本次执行必须停止提交。"""

    def __init__(self, run_id: str, *, details: dict | None = None):
        super().__init__(
            "LEASE_LOST",
            "租约已丢失，本次执行不得再提交进度",
            status=409,
            details={"run_id": run_id, **(details or {})},
        )


class ExecutionService:
    """租约领取、心跳、栅栏进度提交、暂停/取消收尾与回收分支。

    所有进度提交都必须在同一事务中匹配 run_id、epoch 与当前租约
    （fencing token 语义）；旧执行器提交被拒绝（Atlas-02 §3.2 第 1 条）。
    """

    def __init__(
        self,
        *,
        tasks: TaskRepository,
        runs: RunRepository,
        events: TaskEventRepository,
        operations: OperationRepository,
        clock: Clock,
        db: Session,
    ):
        self._tasks = tasks
        self._runs = runs
        self._events = events
        self._operations = operations
        self._clock = clock
        self._db = db

    # -- 领取 --

    async def claim_next(
        self,
        worker_id: str,
        *,
        lease_seconds: int = LEASE_SECONDS,
        graph_version: str = GRAPH_VERSION,
        kind_graph_versions: Mapping[str, str] | None = None,
        trace_id: str = "",
    ) -> LeaseClaim | None:
        """按任务 kind 选择图版本（W17）：kind_graph_versions 命中则用映射值，
        否则用缺省 graph_version；恢复执行沿用 run 已记录版本（§3.2 第 6 条）。"""
        """领取一个到期任务：FOR UPDATE SKIP LOCKED，写 lease_owner/lease_until/epoch。

        同一任务复用同一 run 行并递增 epoch（运行世代 = fencing token）；
        检查点引用保留，供恢复时比对已提交步骤（§3.2 第 7 条）。
        """
        now = self._clock.now()
        task = await self._tasks.claim_candidate(now)
        if task is None:
            # 无到期候选：立即结束事务，避免持有 ACCESS SHARE 锁阻塞 TRUNCATE/DDL
            self._db.rollback()
            return None
        target = internal_transition(task.status, "acquire")
        if target is None:  # 理论不可达：候选仅 QUEUED/RETRY_WAIT
            self._db.rollback()
            return None
        run = await self._runs.get_active(task.id)
        if run is None:
            run = RunRecord(
                id=str(uuid.uuid4()),
                task_id=task.id,
                graph_version=(kind_graph_versions or {}).get(task.kind, graph_version),
                epoch=1,
                lease_owner=worker_id,
                lease_until=now + timedelta(seconds=lease_seconds),
                attempt=1,
                remaining_steps=None,
                created_at=now,
                updated_at=now,
                active=True,
            )
            await self._runs.add(run)
        else:
            # W17：W02 遗留占位运行（w02-mock，从未执行 epoch=0）在领取时落定
            # 真实图版本；已执行过的运行沿用记录版本，不做未受测迁移（§3.2 第 6 条）
            if run.graph_version == LEGACY_PLACEHOLDER_VERSION and run.epoch == 0:
                run.graph_version = (kind_graph_versions or {}).get(task.kind, graph_version)
            run.epoch += 1
            run.lease_owner = worker_id
            run.lease_until = now + timedelta(seconds=lease_seconds)
            run.attempt += 1
            run.active = True
            run.updated_at = now
            await self._runs.update(run)
        task.status = target
        task.version += 1
        task.updated_at = now
        await self._tasks.update(task)
        await self._append_event(task, "task.status", trace_id=trace_id, extra={"epoch": run.epoch})
        self._db.commit()
        assert run.lease_until is not None  # 领取事务内必然已设置
        return LeaseClaim(
            task=task,
            run=run,
            worker_id=worker_id,
            lease_until=run.lease_until,
            lease_seconds=lease_seconds,
        )

    # -- 心跳 --

    async def heartbeat(self, claim: LeaseClaim) -> bool:
        """续租。返回 False 表示租约已丢失（旧执行器），调用方必须停止执行。"""
        now = self._clock.now()
        ok = await self._runs.heartbeat(
            claim.run.id,
            claim.run.epoch,
            claim.worker_id,
            now=now,
            lease_until=now + timedelta(seconds=claim.lease_seconds),
        )
        self._db.commit()
        return ok

    # -- 栅栏进度提交 --

    async def save_progress(
        self,
        claim: LeaseClaim,
        *,
        checkpoint_ref: str | None = None,
        remaining_steps: int | None = None,
        trace_id: str = "",
        step_event: dict | None = None,
    ) -> None:
        """步骤进度提交：fencing 校验、检查点引用与步骤事件在同一事务内完成。

        租约不匹配（旧执行器）时回滚并抛 LeaseLostError——旧提交被拒。
        """
        now = self._clock.now()
        ok = await self._runs.fenced_touch(
            claim.run.id,
            claim.run.epoch,
            claim.worker_id,
            now=now,
            lease_until=now + timedelta(seconds=claim.lease_seconds),
            checkpoint_ref=checkpoint_ref,
            remaining_steps=remaining_steps,
        )
        if not ok:
            self._db.rollback()
            raise LeaseLostError(claim.run.id, details={"epoch": claim.run.epoch})
        if step_event is not None:
            await self._append_event(claim.task, "step", trace_id=trace_id, extra=step_event)
        self._db.commit()

    # -- 完成 --

    async def complete(
        self,
        claim: LeaseClaim,
        *,
        outcome: TaskStatus,
        error_code: str | None = None,
        trace_id: str = "",
    ) -> TaskRecord:
        """结束运行：RUNNING → SUCCEEDED/FAILED；释放租约（active=False）。

        先做 fencing 校验再改任务状态：租约丢失时拒绝完成（旧执行器不得终结任务）。
        """
        if outcome not in (TaskStatus.SUCCEEDED, TaskStatus.FAILED):
            raise TaskError("VALIDATION_ERROR", "outcome 须为 SUCCEEDED 或 FAILED", status=422)
        now = self._clock.now()
        ok = await self._runs.fenced_touch(
            claim.run.id, claim.run.epoch, claim.worker_id, now=now, active=False
        )
        if not ok:
            self._db.rollback()
            raise LeaseLostError(claim.run.id, details={"epoch": claim.run.epoch})
        task = await self._tasks.lock_by_id(claim.task.id)
        if task is None:
            self._db.rollback()
            raise TaskError("TASK_NOT_FOUND", "任务不存在", status=404)
        trigger = "validated" if outcome is TaskStatus.SUCCEEDED else "unrecoverable"
        target = internal_transition(task.status, trigger)
        if target is None:
            self._db.rollback()
            raise TaskError(
                "TASK_STATE_CONFLICT",
                "当前状态不能结束运行",
                status=409,
                details={"status": task.status.value},
            )
        task.status = target
        task.version += 1
        task.updated_at = now
        await self._tasks.update(task)
        extra: dict = {"outcome": target.value, "epoch": claim.run.epoch}
        if error_code:
            extra["error_code"] = error_code
        await self._append_event(task, "task.status", trace_id=trace_id, extra=extra)
        from atlas.application.task import TERMINAL_EVENT

        await self._append_event(task, TERMINAL_EVENT, trace_id=trace_id, extra=extra)
        self._db.commit()
        return task

    # -- 暂停收尾（Worker 在步骤边界驱动） --

    async def save_pause(
        self, claim: LeaseClaim, *, checkpoint_ref: str, trace_id: str = ""
    ) -> TaskRecord:
        """PAUSING → 检查点已保存 → PAUSED，释放租约（Atlas-02 §3.1）。"""
        task = await self._tasks.lock_by_id(claim.task.id)
        if task is None:
            self._db.rollback()
            raise TaskError("TASK_NOT_FOUND", "任务不存在", status=404)
        if task.status is not TaskStatus.PAUSING:
            self._db.rollback()
            raise TaskError(
                "TASK_STATE_CONFLICT",
                "任务已不在暂停流程中",
                status=409,
                details={"status": task.status.value},
            )
        target = internal_transition(task.status, "checkpoint_saved")
        assert target is not None  # 状态机保证
        now = self._clock.now()
        ok = await self._runs.fenced_touch(
            claim.run.id,
            claim.run.epoch,
            claim.worker_id,
            now=now,
            checkpoint_ref=checkpoint_ref,
            active=False,
        )
        if not ok:
            self._db.rollback()
            raise LeaseLostError(claim.run.id, details={"epoch": claim.run.epoch})
        task.status = target
        task.version += 1
        task.updated_at = now
        await self._tasks.update(task)
        await self._append_event(
            task,
            "task.status",
            trace_id=trace_id,
            extra={"epoch": claim.run.epoch, "checkpoint": True},
        )
        self._db.commit()
        return task

    # -- 取消收尾 --

    async def finish_cancel(
        self, claim: LeaseClaim, *, unknown_effect: bool, trace_id: str = ""
    ) -> TaskRecord:
        """CANCELLING 收尾：在途动作处理完 → CANCELLED；写效果未知 → NEEDS_REVIEW。"""
        task = await self._tasks.lock_by_id(claim.task.id)
        if task is None:
            self._db.rollback()
            raise TaskError("TASK_NOT_FOUND", "任务不存在", status=404)
        if task.status is not TaskStatus.CANCELLING:
            self._db.rollback()
            raise TaskError(
                "TASK_STATE_CONFLICT",
                "任务已不在取消流程中",
                status=409,
                details={"status": task.status.value},
            )
        trigger = "unknown_effect" if unknown_effect else "inflight_processed"
        target = internal_transition(task.status, trigger)
        assert target is not None
        now = self._clock.now()
        ok = await self._runs.fenced_touch(
            claim.run.id, claim.run.epoch, claim.worker_id, now=now, active=False
        )
        if not ok:
            self._db.rollback()
            raise LeaseLostError(claim.run.id, details={"epoch": claim.run.epoch})
        task.status = target
        task.version += 1
        task.updated_at = now
        await self._tasks.update(task)
        await self._append_event(
            task, "task.status", trace_id=trace_id, extra={"epoch": claim.run.epoch}
        )
        self._db.commit()
        return task

    # -- 等待审批/等待输入时释放租约 --

    async def release_for_waiting(self, claim: LeaseClaim, *, trace_id: str = "") -> None:
        """RUNNING → WAITING_* 后释放租约（§3.1：等待人工不占租约）。"""
        now = self._clock.now()
        ok = await self._runs.fenced_touch(
            claim.run.id, claim.run.epoch, claim.worker_id, now=now, active=False
        )
        if not ok:
            self._db.rollback()
            raise LeaseLostError(claim.run.id, details={"epoch": claim.run.epoch})
        self._db.commit()

    async def abandon_run(self, claim: LeaseClaim) -> None:
        """仅失活运行行、不改任务状态（任务已被外部路径终结时使用）。"""
        now = self._clock.now()
        ok = await self._runs.fenced_touch(
            claim.run.id, claim.run.epoch, claim.worker_id, now=now, active=False
        )
        if not ok:
            self._db.rollback()
            raise LeaseLostError(claim.run.id, details={"epoch": claim.run.epoch})
        self._db.commit()

    async def mark_needs_review(
        self, claim: LeaseClaim, *, reason: str = "", trace_id: str = ""
    ) -> TaskRecord:
        """写效果未知：RUNNING/PAUSING/CANCELLING → NEEDS_REVIEW（§3.1 核查分支）。"""
        task = await self._tasks.lock_by_id(claim.task.id)
        if task is None:
            self._db.rollback()
            raise TaskError("TASK_NOT_FOUND", "任务不存在", status=404)
        target = internal_transition(task.status, "unknown_effect")
        if target is None:
            self._db.rollback()
            raise TaskError(
                "TASK_STATE_CONFLICT",
                "当前状态不能进入核查",
                status=409,
                details={"status": task.status.value},
            )
        now = self._clock.now()
        ok = await self._runs.fenced_touch(
            claim.run.id, claim.run.epoch, claim.worker_id, now=now, active=False
        )
        if not ok:
            self._db.rollback()
            raise LeaseLostError(claim.run.id, details={"epoch": claim.run.epoch})
        task.status = target
        task.version += 1
        task.updated_at = now
        await self._tasks.update(task)
        extra: dict = {"epoch": claim.run.epoch}
        if reason:
            extra["reason"] = reason
        await self._append_event(task, "task.status", trace_id=trace_id, extra=extra)
        self._db.commit()
        return task

    # -- 延迟排队（重任务槽位不可用等暂时性等待） --

    async def defer_to_retry_wait(
        self,
        claim: LeaseClaim,
        *,
        delay_seconds: int,
        trace_id: str = "",
        reason: str = "",
    ) -> TaskRecord:
        """RUNNING → RETRY_WAIT，设置下次可执行时间并释放租约（§3.1）。"""
        task = await self._tasks.lock_by_id(claim.task.id)
        if task is None:
            self._db.rollback()
            raise TaskError("TASK_NOT_FOUND", "任务不存在", status=404)
        target = internal_transition(task.status, "retry")
        if target is None:
            self._db.rollback()
            raise TaskError(
                "TASK_STATE_CONFLICT",
                "当前状态不能延迟排队",
                status=409,
                details={"status": task.status.value},
            )
        now = self._clock.now()
        ok = await self._runs.fenced_touch(
            claim.run.id, claim.run.epoch, claim.worker_id, now=now, active=False
        )
        if not ok:
            self._db.rollback()
            raise LeaseLostError(claim.run.id, details={"epoch": claim.run.epoch})
        task.status = target
        task.available_at = now + timedelta(seconds=delay_seconds)
        task.version += 1
        task.updated_at = now
        await self._tasks.update(task)
        extra = {"epoch": claim.run.epoch, "available_at": task.available_at.isoformat()}
        if reason:
            extra["reason"] = reason
        await self._append_event(task, "task.status", trace_id=trace_id, extra=extra)
        self._db.commit()
        return task

    # -- 回收分支（回收器权威路径，非租约持有者） --

    async def reclaim_expired_run(self, run_id: str, *, trace_id: str = "reclaim") -> str:
        """租约过期回收（Atlas-02 §3.2 第 7 条）。返回处置动作名。

        分支覆盖 RUNNING / PAUSING / CANCELLING；进程崩溃同样落入这些分支。
        已完成动作不重做：恢复执行前由图回放比对检查点与操作账本。
        """
        run = await self._runs.get_by_id(run_id)
        if run is None or not run.active:
            # 无可回收运行：结束事务，避免持有锁
            self._db.rollback()
            return "skipped"
        task = await self._tasks.lock_by_id(run.task_id)
        if task is None:
            # 任务已删除（级联）：直接失活运行行
            run.active = False
            run.lease_owner = ""
            run.lease_until = None
            run.updated_at = self._clock.now()
            await self._runs.update(run)
            self._db.commit()
            return "skipped"
        unknown = await self.has_unknown_write(run.task_id)
        now = self._clock.now()
        action: str
        if task.status is TaskStatus.RUNNING:
            if unknown:
                target = internal_transition(task.status, "unknown_effect")
                action = "needs_review"
            else:
                target = internal_transition(task.status, "retry")
                action = "requeued"
        elif task.status is TaskStatus.PAUSING:
            if run.checkpoint_ref:
                target = internal_transition(task.status, "checkpoint_saved")
                action = "paused"
            else:
                target = internal_transition(task.status, "requeue")
                action = "requeued"
        elif task.status is TaskStatus.CANCELLING:
            if unknown:
                target = internal_transition(task.status, "unknown_effect")
                action = "needs_review"
            else:
                target = internal_transition(task.status, "inflight_processed")
                action = "cancelled"
        else:
            # 任务已处于其他状态（如用户已取消）：仅失活运行行
            target = None
            action = "skipped"
        if target is not None:
            task.status = target
            task.version += 1
            task.updated_at = now
            if action == "requeued" and task.status is TaskStatus.RETRY_WAIT:
                task.available_at = now  # 立即可再领取（120 秒内重取得的关键）
            await self._tasks.update(task)
        run.active = False
        run.lease_owner = ""
        run.lease_until = None
        run.updated_at = now
        await self._runs.update(run)
        if target is not None:
            await self._append_event(
                task,
                "task.status",
                trace_id=trace_id,
                extra={"epoch": run.epoch, "reclaim": True, "action": action},
            )
        self._db.commit()
        return action

    async def has_unknown_write(self, task_id: str) -> bool:
        """操作账本中是否存在已发出但无回执的写操作（PREPARED/DISPATCHED 未终结）。"""
        records = await self._operations.list_for_task(task_id)
        return any(r.state in (OperationState.PREPARED, OperationState.DISPATCHED) for r in records)

    # -- 事件（与 TaskService._append_event 同构；触发名为内部调度语义） --

    async def _append_event(
        self, task: TaskRecord, event_type: str, *, trace_id: str, extra: dict | None = None
    ) -> None:
        seq = await self._events.next_seq(task.id)
        payload: dict = {
            "seq": seq,
            "version": task.version,
            "status": task.status.value,
            "trace_id": trace_id,
        }
        if extra:
            payload.update(extra)
        await self._events.append(task.id, seq, event_type, payload, trace_id)
        task.last_seq = seq


class HeavySlotService:
    """跨进程重任务槽位（Atlas-02 §3.2 第 2 条）。

    浏览器与编译共享 heavy 槽位；先申请后启动；无槽位时延迟排队，禁止忙等。
    租约异常时转移槽位：设计要求「先确认旧隔离实例已停止」——W03 假工具阶段
    以租约过期且无心跳作为停止判据；真实隔离实例确认随 W09 引入（诚实标记）。
    """

    def __init__(self, *, slots: HeavySlotRepository, clock: Clock, db: Session):
        self._slots = slots
        self._clock = clock
        self._db = db

    async def try_acquire(
        self,
        slot_name: str,
        *,
        run_id: str,
        task_id: str,
        worker_id: str,
        lease_seconds: int = LEASE_SECONDS,
    ) -> bool:
        now = self._clock.now()
        await self._slots.ensure(slot_name)
        slot = await self._slots.get_for_update(slot_name)
        if slot is None:  # ensure 后理论不可达
            self._db.rollback()
            return False
        if (
            slot.holder_run_id
            and slot.holder_run_id != run_id
            and slot.lease_until is not None
            and slot.lease_until > now
        ):
            self._db.commit()  # 释放行锁
            return False
        # 租约异常（过期或无持有者）：转移槽位；旧持有者已无法心跳续租
        slot.holder_run_id = run_id
        slot.holder_task_id = task_id
        slot.holder_worker = worker_id
        slot.lease_until = now + timedelta(seconds=lease_seconds)
        slot.epoch += 1
        await self._slots.save(slot)
        self._db.commit()
        return True

    async def heartbeat(
        self, slot_name: str, run_id: str, worker_id: str, *, lease_seconds: int = LEASE_SECONDS
    ) -> bool:
        now = self._clock.now()
        slot = await self._slots.get_for_update(slot_name)
        if slot is None:
            self._db.commit()
            return False
        if slot.holder_run_id != run_id or slot.holder_worker != worker_id:
            self._db.commit()
            return False
        if slot.lease_until is not None and slot.lease_until <= now:
            self._db.commit()
            return False  # 已过期：由回收器转移，本执行器应停止重活
        slot.lease_until = now + timedelta(seconds=lease_seconds)
        await self._slots.save(slot)
        self._db.commit()
        return True

    async def release(self, slot_name: str, run_id: str) -> bool:
        ok = await self._slots.release_run(slot_name, run_id)
        self._db.commit()
        return ok

    async def reclaim_expired(self) -> int:
        """回收器用：转移过期槽位租约。返回转移数量。"""
        now = self._clock.now()
        expired = await self._slots.find_expired(now)
        for slot in expired:
            slot.holder_run_id = ""
            slot.holder_task_id = ""
            slot.holder_worker = ""
            slot.lease_until = None
            await self._slots.save(slot)
        self._db.commit()
        return len(expired)
