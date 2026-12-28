# ADR-0005 · W05 策略与审批技术决策

- **状态** 已采纳（2026-12-28）
- **范围** M05 策略与审批（W05）；影响 W03（租约与恢复）、W04（模型出站）、W07（工具与回执）、W11（调度）的消费方式
- **依据** Atlas-02 §4 M05/§3.1 状态机，Atlas-03 W05 工单与 AT05 用例，ADR-0002 状态机冻结

## 决策

1. **策略为纯函数、端口冻结**：evaluate_policy 不做任何 I/O、不读环境，计算顺序按设计冻结
   （硬拒绝 → 项目/数据/目的地 → 工具允许列表 → 预算 → 授权匹配），默认拒绝；reasons 为机器可读代码。
   PolicyPort（atlas/ports/policy.py）与 DefaultPolicy 冻结给 W04/W07 消费，避免各执行路径私藏策略副本。
2. **动作摘要绑定全部契约字段**：owner/task/step/tool/tool_version/规范化参数/目标/内容校验值/
   policy_version/风险/数据级别/效果/有效期（默认 24h）经规范化 JSON + SHA-256 绑定；任何绑定值变化
   即摘要变化、原批准失效。执行前以「传入动作」重算摘要比对（篡改检查），不一致 409 且审计留痕。
3. **操作键语义**：op_key = 任务 + 逻辑步骤 + 工具 + 意图版本，跨重试稳定；账本表对 op_key 唯一。
   同一意图最多一条操作记录，这是「同一意图最多执行一次」的数据库级保证。
4. **活跃审批唯一性用部分唯一索引**：uq_approvals_active 仅约束 (task_id, op_key) 在
   status IN (PENDING, APPROVED) 时唯一；历史状态（REJECTED/EXPIRED/CONSUMED/SUPERSEDED）不占位，
   保留完整审批史。PostgreSQL 部分索引由迁移 0004 落地。
5. **账本优先的执行分派**：execute_approved 先按 op_key 查账本，已有记录直接按账本状态分派
   （CONFIRMED 返回原结果；PREPARED/DISPATCHED 409 在途；UNKNOWN 409 须先对账；NOT_SENT 409 须重新审批），
   再走任务/审批检查。恢复场景（任务 NEEDS_REVIEW、账本 UNKNOWN）因此得到语义准确的
   OPERATION_NEEDS_REVIEW 而非笼统状态冲突。无账本记录时仍以任务 RUNNING 为前置（租约校验 W03 落地）。
6. **同事务消耗批准与唯一插入**：消耗批准（CONSUMED）与插入 PREPARED 在同一事务；并发由 op_key
   唯一约束裁决，败者回滚（不消耗批准）后按已有账本分派。派发成功（DISPATCHED）先提交再发送，
   发送携带幂等键（= op_key）；可信回执 → CONFIRMED，已知未发送 → NOT_SENT，不确定 → UNKNOWN。
7. **结果未知进 NEEDS_REVIEW，对账后恢复**：mark_unknown 将账本置 UNKNOWN 且任务转 NEEDS_REVIEW；
   reconcile 按幂等键查询下游回执（ReceiptQuery 端口，W07 接真实工具后替换 FakeSender），查得 → CONFIRMED，
   查无 → 409 可重试。用户以 RECONCILE 命令（须附证据）结束核查：已成功 → QUEUED 继续，
   确认未执行 → CANCELLED。未经确认绝不自动重试。
8. **NOT_SENT 重执行须重新审批**：已知未发送的操作不自动重发，重新执行须发起新审批（新批准），
   防止把「未发送」当作可无限复用的通行证。
9. **L4 重新认证经请求体口令**：决定端点接受 reauth_password（仅 L4 必需），服务层以 Argon2 校验
   用户口令；缺失 403 REAUTH_REQUIRED、错误 401 REAUTH_FAILED。口令不落审计、不进摘要。
   L5 与 secret 数据在策略层硬拒绝，Agent 路径永不触达。
10. **预授权摘要只绑定动作**：compute_preauth_digest 不含 owner/task/step/有效期，跨任务可复用；
    精确预授权（L3）以该摘要匹配 PolicyContext.preauthorized。动作摘要仍绑定完整上下文，二者不混用。
11. **幂等重试与时间漂移**：审批请求的幂等比较以「原审批有效期」重算摘要，隔离两次请求间的
    时间漂移；摘要未变的重复请求返回原审批，绑定变化则原批准失效（SUPERSEDED）并新建。
12. **apply_internal / emit_event 不提交**：任务状态机内部转换与事件发射不在服务层提交，
    由 ApprovalService 与审批/账本变更同事务提交，保证「状态变更与审批消耗」原子性（与 mock_* 系列
    自提交方法刻意区分，避免误用）。
13. **审计只存摘要与证据引用**：审计记录动作、目标 ID 与结果码；动作明文只存在于审批摘要
    （用户决策所需），回执等敏感证据只存引用/幂等键，不存明文。
14. **对账 HTTP 端点随 W07**：reconcile 当前为服务层能力（mock worker 与测试消费）；真实下游回执
    查询接入时再暴露 HTTP 端点并冻结契约，避免过早固化查询接口形态。
15. **演示诚实标记**：mock worker --with-approval 使用 DemoSender 模拟外发（非真实外部系统），
    用于公网联调审批链路与操作账本；真实工具网关与回执查询随 W07。验收记录按「模拟通过/未验证」如实标注。
16. **前端审批面板**：任务详情页新增审批与操作账本面板（W12 骨架延续）；L4 待审显示重新认证口令
    输入；MSW handlers 模拟 REAUTH_REQUIRED 等行为供组件测试。真实浏览器联调随 W12 完整阶段。
17. **gen-types.sh 路径修复**：脚本原以 ../.. 定位仓库根（实际解析到 apps/），修正为 ../../..；
    登记 issue #19。

## 后果

- W04/W07 必须经 PolicyPort 产出动作提案并消费 ActionProposal/PolicyOutcome，不得绕过策略直接外发。
- W03 落地真实租约后，execute_approved 的任务 RUNNING 前置将替换为「同一事务中校验租约」。
- W07 接入真实回执后替换 ReceiptQuery 实现并暴露对账端点；FakeSender 仅存于测试与演示。
- 部分唯一索引依赖 PostgreSQL；其他数据库需等效约束（不在当前范围）。
