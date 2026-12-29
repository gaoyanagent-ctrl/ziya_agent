# ADR-0019：W19 多轮对话（图编排第三批：对话记忆与流式）

- **状态**：已接受（2026-12-29）
- **关联**：Atlas-02 §M04（上下文预算/流式响应）、ADR-0017（W17 对话图）、
  issues.md #32/#34

## 背景

W17 交付单轮问答后，issue #32 记录多轮记忆与流式输出未落地。既有基础：
网关端口（Atlas-02 §M04）已有 stream 契约且路由层完整实现；ContextSegments
已有 recent 段（近期对话）；W02 契约预留 conversation_id 字段（接受但未
持久化）。

## 决策

1. **会话模型**：会话 = 根任务 + 跟进任务链。跟进 API 面复用 W02 预留的
   conversation_id 字段（服务层映射为任务 parent_id）。服务层校验：必须存在、
   同属主、且为 chat 任务（PARENT_NOT_FOUND 404 / PARENT_INVALID 400）——
   此前 parent_id 不经 API 接受亦无校验，属安全纪律补强。
2. **图版本 w19-chat**：新图版本注册（w17-chat 保留：旧运行沿用记录版本，
   不做未受测迁移，§3.2 第 6 条）；kind 分派 chat → w19-chat。
3. **记忆持久化（不新建表）**：Worker 以对话根 id 为检查点 thread_id；
   图状态 history 承载对话历史（JSON 可序列化，随检查点持久化）。新一轮
   （run.epoch=1）= 检查点历史 + 本轮用户消息；epoch>1 为同轮恢复，走通用
   恢复分支（中断续跑/崩溃重跑），不重复注入用户消息。
4. **上下文纪律**：ContextSegments.recent 段携带完整历史；截断由网关
   plan_context 上下文预算决定（Atlas-02：用户约束永不静默截断），图内
   不自行截断。
5. **流式**：answer 节点优先 gateway.stream——delta 经 step 事件增量推送
   （partial=True），末事件携带完整 answer/turn；网关无 stream 能力时诚实
   回退 generate（不是失败）；异常纪律同 W17（MODEL_CALL_FAILED，异常细节
   不入事件）。
6. **前端**：ChatPage 升级为会话页（会话区消息对 + 跟进发起器 + 新对话）；
   活动任务订阅 SSE step 事件做 delta 增量渲染；TaskDetailPage 渲染 delta
   片段；新增会话查询端点 GET /api/v1/tasks/{id}/conversation（用户/助手
   消息对，按创建时间排序；助手回答取 chat-answer 最终事件）。

## 后果

- 正面：对话跟进真实携带记忆（第二轮模型请求 recent 段含第一轮完整问答）；
  流式输出经 SSE 增量呈现；conversation_id 契约字段落地；parent_id 校验
  补强安全纪律。
- 代价/诚实标记：会话谱系查询按树处理但前端维持单链对话；对话页流式为
  delta 拼接 + 轮询兜底，逐 token 节流渲染未做；会话列表/历史侧栏未落地
  （#34）；真实 Spark 流式调用经部署冒烟单独记录（费用门控）。
