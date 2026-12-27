# ADR-0002 · W02 任务与事件契约冻结决策

- **状态** 已采纳（2026-12-27）
- **范围** M02 任务与事件（W02）；影响 W03/W04/W07/W10/W12 的消费方式
- **依据** Atlas-02 §3.1/§5/§6，Atlas-03 W02 工单

## 决策

1. **幂等重放语义**：idempotency_keys.response 保存原响应（状态码 + 快照 JSON），
   相同键与内容原样重放；请求摘要为规范化 JSON（键排序）的 SHA-256。
   并发竞争由 (owner_id, route, key) 唯一约束 + 保存点插入裁决。
2. **rerun 冻结为仅终态可用**；命令必须携带 If-Match，但 rerun 不递增原任务版本。
   非终态重跑语义留待用户反馈后再议（避免与在途执行竞争）。
3. **默认项目**：未指定 project_id 时自动创建/归属「个人收件箱」；
   build 必须显式 project_id，learn 必须 material_refs。projects 表 W02 建立，
   完整项目 API 归 W10；(owner_id, name) 唯一约束随 W10 设计。
4. **goal 存储**：目标文本（1–16000 字符）直接存 goal_ref 列；
   大文件引用语义 W07/W10 再引入。
5. **暂不持久化字段**：model_mode、requested_scopes、attachment_ids、conversation_id
   在 W02 接受并校验，消费方分别为 W04/W07/W10。
6. **SSE**：15 秒心跳（注释帧 `: heartbeat`）、1 秒轮询（数据库通知唤醒为优化项，未实现）、
   服务端流上限 1800 秒；终态且事件送完后关闭流。
   「游标早于保留期返回 reset」分支：事件修剪未实现（W13），该分支当前不可达。
7. **Worker 为模拟实现**：mock_acquire/mock_complete/emit_step_event 与
   apps/worker/mock_worker.py 只做状态机驱动与事件生产；
   真实租约（FOR UPDATE SKIP LOCKED）、fencing token、检查点恢复属 W03。
   runs「活动运行部分唯一」索引随 W03 租约落地。
8. **索引补充**：在文档两索引（status+available_at+priority、project_id+created_at）
   之外增加 ix_tasks_owner_created——owner 范围是强制安全边界。
9. **分页**：keyset（created_at desc, id desc），游标 base64url(JSON)；
   limit 默认 20、最大 100（超限 422）；last_seq 每页 N+1 查询，批量聚合 W10 优化。
10. **头部契约**：缺 Idempotency-Key / If-Match → 400
    （IDEMPOTENCY_KEY_REQUIRED / IF_MATCH_REQUIRED）；ETag 为强格式 "<version>"。
11. **cancel 语义**：空闲态（QUEUED/PAUSED/RETRY_WAIT/WAITING_*）直达 CANCELLED；
    在途态（RUNNING/PAUSING/CANCELLING）进入 CANCELLING；NEEDS_REVIEW 只允许 reconcile。
    reconcile 必须附证据（evidence 非空，否则 422）。
12. **available_actions 单一规则来源**：由 atlas/domain/task.py 状态机派生，
    路由层不得另行硬编码。

## 后果

- W12 以 docs/contracts/openapi.json 生成客户端；契约变更必须重新生成快照并提交（contract-check 门禁）。
- W03 实现真实租约后，mock_* 入口保留为测试夹具，生产路径切换为租约领取。
- 事件修剪与 reset 分支在 W13 运维工单补齐。
