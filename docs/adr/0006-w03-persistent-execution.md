# ADR-0006 · W03 持久化执行技术决策

- **状态** 已采纳（2026-12-28）
- **范围** M03 持久化执行（W03）；影响 W04（模型网关挂接工作图）、W07（真实工具与回执）、W09（隔离实例）、W11（调度）的消费方式
- **依据** Atlas-02 §3.1/§3.2，Atlas-03 W03 工单与 AT03 用例，ADR-0001（LangGraph 1.3.6 + PostgresSaver、schema 分离），ADR-0002（状态机冻结），ADR-0005（审批与操作账本）

## 决策

1. **租约 + fencing 为并发唯一权威**：领取用 FOR UPDATE SKIP LOCKED（QUEUED/RETRY_WAIT 且到期，
   priority 降序、available_at 与 id 升序）；同一任务复用同一 run 行并递增 epoch（运行世代 = fencing token）。
   一切进度提交（save_progress/complete/save_pause/finish_cancel/defer/release）必须在同一事务匹配
   run_id + epoch + 当前持有者 + 未过期租约（fenced_touch）；不匹配即回滚并抛 LeaseLostError（409）。
   旧执行器的写入被数据库语义拒绝，不依赖应用层自觉。
2. **活动运行部分唯一索引（软去重）**：uq_runs_active_task 仅约束 runs(task_id) 在 active=true 时唯一；
   历史 run 行保留（审计与恢复比对）。迁移 0005 以「每任务保留最新一行」完成软去重后建索引。
   active 语义：活动 = 可被心跳续租并被 fencing 校验；回收/收尾/等待人工均置 active=false。
3. **重任务槽位以租约为停止判据**：app.heavy_slots 单行槽位（holder_run_id/holder_worker/lease_until/epoch）；
   try_acquire 先到先得（同持有者可续占），心跳续租，执行完毕即释放；租约过期由回收器转移给新持有者。
   槽位不可用 → 图中断延迟（defer）→ Worker 置 RETRY_WAIT + 未来 available_at（30 秒，禁止忙等）。
   真实隔离实例确认属 W09（issue #6）；W03 以「同时最多 1 个重任务在跑」为验收边界。
4. **图版本注册表 + 诚实失败**：run 记录 graph_version；Worker 按版本查注册表（atlas/graphs/registry.py），
   未注册版本 → 任务失败 GRAPH_VERSION_UNSUPPORTED，不做未受测的静默迁移；恢复执行沿用 run 上记录的
   版本（领取不覆盖）。Worker 独立进程必须显式 register_default()（否则注册表为空——故障注入脚本
   首次运行即发现此缺陷，issue #20）。
5. **中断语义按 LangGraph 1.3.6 实测冻结**：ainvoke 不抛 GraphInterrupt，返回结果携带 __interrupt__；
   暂停、审批等待、槽位延迟一律用 interrupt() 表达（非终局）；被中断节点在恢复时从头重执行；
   恢复消息一律由 Worker 服务端生成（审批 id 取自账本/审批记录），客户端不得传入任意图状态；
   崩溃恢复 = 无中断但有挂起节点时 ainvoke(None) 重跑挂起节点（检查点 + 操作账本保证不重做）。
6. **暂停/恢复不丢位置、不重做**：暂停命令置 PAUSING → 图中断于步骤边界（暂停时不启动新工具）→
   Worker save_pause（PAUSING → 检查点已保存 → PAUSED，释放租约）；RESUME → QUEUED → 再领取（epoch+1）→
   从检查点继续，已完成步骤不重做。等待人工不占租约、不占活跃时间预算（恢复时刷新 deadline，§3.2 第 5 条）。
7. **回收器分支覆盖崩溃与半收尾**（扫描 15 秒，租约 60 秒，60+15 < 120 为 AT03 通过条件的冻结配置）：
   RUNNING → 无未知写则 requeue（available_at=now，立即可再领取）/ 有未知写则 NEEDS_REVIEW；
   PAUSING → 检查点已保存则 PAUSED / 未保存则 requeue（暂停意图未完成）；
   CANCELLING → 账本干净则 CANCELLED / 有未知写则 NEEDS_REVIEW。回收同时转移过期重任务槽位。
8. **事务纪律（与 W02/W05 一致并加固）**：服务负责 commit/rollback，仓储只 add/flush/条件更新；
   领取事务极短（仅数据库行操作）；外部调用（模型、工具、审批外发）绝不持有事务；只读状态检查立即回滚。
   所有提前返回路径必须结束事务——claim_next 无候选分支曾泄漏 ACCESS SHARE 锁阻塞后续 TRUNCATE/DDL
   （issue #21，已修复：None 分支显式回滚；测试 harness 会话由 autouse 夹具统一关闭）。
9. **循环保护计数口径**：连续相同工具参数且无新增结果才退出（REPEAT_LOOP）；同一步骤的退避重试
   不计入循环保护（重试上限 read_retry_max=2 控制）；相同工具键但游标已推进（确有新增结果）时重新计数
   （loop_anchor_cursor 口径）。只读临时错误退避 2/8 秒基数加抖动；真实工具 Retry-After 以 W07 接入为准。
10. **检查点 schema 分离（ADR-0001 落地）**：业务表在 app，检查点在 langgraph schema；PostgresSaver 连接池
    search_path 以 URL 编码 options 注入（禁止 URI 与关键字混用，否则池打开挂起）；池 autocommit；
    检查点 thread_id = run.id，跨世代复用（恢复比对已提交步骤）。
11. **验证手段 = 故障注入脚本**：scripts/fault_inject_w03.py 复现 AT03 操作（强停 → 回收 → 恢复 → 旧提交被拒 →
    暂停/恢复），回收器与 Worker 为真实子进程、全部提交经真实数据库；节点事件示例导出至
    docs/examples/w03-node-events.jsonl（真实运行数据）。首次运行暴露 issue #20（Worker 注册缺失）。
12. **诚实边界**：工具执行为确定性假工具（模拟执行）；审批外发回执为模拟标记（simulated=True，真实回执随 W07）；
    强停为进程内异常模拟（等价 SIGKILL：不写状态、不释放租约），真实进程强停复测随 W13 预发冒烟；
    120 秒窗口以短租约等价验证 + 冻结配置断言（60+15<120）达成，真实 60 秒租约时序复测随 W13。
