# ADR-0017：W17 对话真实执行与 Worker 常驻（图编排第一批）

- **状态**：已接受（2026-12-28）
- **关联**：Atlas-02 §3.2（图编排）、ADR-0006（W03 冻结口径）、ADR-0007（W04）、
  issues.md #22/#27/#29/#31/#32

## 背景

用户提交对话（kind=chat）后任务永远「排队中」：部署只有 API + frp，Worker
常驻进程未运行；且 W02 时代 TaskService 为每个任务预建 `w02-mock` 占位运行行，
真实 Worker 按「不覆盖运行版本」纪律领取后会因版本未注册而失败——API 创建
的任务从未被真实 Worker 执行过（W03 起的验证均绕过 API 预建运行行）。

## 决策

1. **对话图 w17-chat**（atlas/graphs/chat.py）：单节点 answer——经 GraphRuntime
   注入的 ModelGateway（W04）完成调用；隐私映射从严（任务 privacy=private →
   DataLevel.PERSONAL，云出口全断）；回答经 emit_step 以 step 事件回写
   （SSE 实时推送），图内不落盘、不触网、不读密钥。
2. **按 kind 分派图版本**：claim_next 新增 kind_graph_versions 映射（chat →
   w17-chat，其余仍 w03-1）；W02 遗留占位运行（w02-mock 且 epoch=0 从未执行）
   在领取时落定真实版本——这是有测试覆盖的受控迁移，已执行过的运行仍沿用
   记录版本（§3.2 第 6 条不变）。
3. **网关装配**（Worker._assemble_chat_gateway）：W16 DB 为准（供应商配置），
   空则受信 JSON 引导兜底；出站域名 = 可用供应商域并集（空集 = 网关默认拒绝）；
   用量/路由记录进 FileJsonlUsageSink（模型页路由日志由此获得真实数据）；
   测试经 chat_gateway_factory 注入契约替身。
4. **SSE 订阅补 `step` 类型**：Worker 步骤事件类型一直是 `step`，前端订阅列表
   缺失该类型导致进度/回答无法实时推送（真实缺陷，W17 修复）。
5. **Worker 常驻**：dev-services.sh 纳入 Worker 循环进程；生产部署沿用 W13
   systemd 模板（atlas-worker.service 已有）。
6. **诚实失败**：网关缺失 → MODEL_GATEWAY_UNAVAILABLE；网关异常 →
   MODEL_CALL_FAILED（异常细节不入事件，防密钥/内部信息泄漏）。

## 后果

- 正面：对话提交后由 Worker 真实执行并经模型网关回答（不再永远排队）；
  API 创建的任务首次真正走通真实 Worker 链路；路由日志获得真实流量。
- 代价/诚实标记：当前为单轮问答，多轮记忆与流式输出待后续（#32）；
  research/build/learn 的 kind 分派仍走 w03-1 假工具主图（子图 w08-research/
  w14-learn 已注册但主图分派与 Worker 消费属图编排后续批次，#22/#23/#24/
  #27/#29 不变）；本批验证以契约替身注入网关，真实 Spark 调用经部署冒烟
  单独记录（费用门控）。
