# ADR-0018：W18 调研子图分派（图编排第二批）

- **状态**：已接受（2026-12-29）
- **关联**：Atlas-02 §3.2（图编排）、ADR-0012（W08 调研与浏览器）、ADR-0017（W17 图编排第一批）、
  issues.md #7/#26/#27/#33

## 背景

W17 完成对话（kind=chat）真实执行后，调研任务（kind=research）仍走 w03-1 假工具主图：
调研子图 w08-research 已注册并经 ainvoke 验证（含失败路径），但主图分派与 Worker
消费未落地（#27）。搜索 API 未授权（#7）、真实浏览器未落地（#26），调研管线的
真实搜索环节不可用——分派落地必须同时给出诚实的搜索源策略，绝不以模型常识
冒充搜索结果。

## 决策

1. **kind 分派映射扩展**：claim_next 的 kind_graph_versions 增加 research →
   w08-research；chat 仍 w17-chat；knowledge/build/learn 仍 w03-1 假工具主图
   （诚实标记，#24/#23/#29 口径不变）。
2. **服务注入式构建器分支**：调研子图构建器签名为 build_research_graph(service,
   checkpointer=, graph_version=)，与主图 builder(runtime, …) 不同；Worker 按
   run.graph_version 分支构建，初始状态 {query: goal, limit: 8, errors: []}，
   检查点 thread_id = run.id（与主图纪律一致）。
3. **搜索源策略（诚实纪律）**：未配置录制夹具 → UnavailableSearchSource，
   抛 SEARCH_UNAVAILABLE（503）诚实失败；配置 research_recordings_path →
   RecordedSearchSource（simulated=True 如实标记）。任何情况下都不以模型常识
   或编造内容冒充真实搜索。
4. **抓取走真实 HTTP 管线**：HttpFetchAdapter + SystemResolver（DNS 解析即经
   出口守卫，回环/内网/元数据地址拦截）；测试经 research_service_factory
   注入 SimulatedFetchSource 契约替身（与 W17 网关替身同口径）。
5. **search 节点错误处理（含真实缺陷修复）**：service.search_phase 抛
   ResearchError → {outcome: error, errors: [...]}；route_after_search 原仅
   路由 no_results 直达 finish，error 状态会进入 collect_and_report 被
   all_sources_failed 覆盖（本批修复：error 与 no_results 同样直达 finish）。
6. **终态口径**：outcome=ok → 报告摘要经 step 事件 answer 字段回写（复用
   W17 前端任务详情呈现）→ SUCCEEDED；no_results/all_sources_failed/
   validation_failed/error → errors[-1].code 作为失败码 → FAILED。
7. **可观测性**：Worker 执行崩溃分支原为静默 return crash，本批补充
   logger.error 记录 traceback（atlas.worker），排障不再 blind。

## 后果

- 正面：调研任务由 Worker 真实执行（领取 → 子图编排 → 报告摘要回写）；
  搜索未授权时诚实失败而非虚构结论；抓取环节真实走 HTTP 安全管线。
- 代价/诚实标记：搜索 API 未授权（#7），录制夹具为模拟先行，真实搜索结果
  待授权后以同一端口契约接入验证；真实浏览器未落地（#26）；
  learn/build/knowledge 的 kind 分派未接（#29/#23/#24）；前端无调研专属
  页面，摘要经任务详情 step 事件呈现。
