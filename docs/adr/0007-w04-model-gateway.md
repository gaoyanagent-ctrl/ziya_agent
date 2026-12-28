# ADR-0007 · W04 模型网关技术决策

- **状态** 已采纳（2026-12-28）
- **范围** M04 模型网关（W04）；消费 W05 冻结的 PolicyPort（ADR-0005 后果第 1 条），影响 W07（工具提案）、W08（调研出口）、W14（学习助手）的模型消费方式
- **依据** Atlas-02 §M04，Atlas-03 W04 工单与 AT04 用例，ADR-0005（策略与审批冻结），environment.md §3.1（Spark 实测能力）

## 决策

1. **策略表扩展（经本 ADR 走冻结变更程序）**：ActionEffect 新增两个效果并写入基线风险表——
   MODEL_PRIVATE_INFERENCE（L1，私网批准模型推理）与 MODEL_CLOUD_EGRESS（L3，商业云模型出站）。
   MODEL_CLOUD_EGRESS 计入 EGRESS_EFFECTS（云出站是数据边界检查对象）；私网推理不跨私网边界，
   不计入。POLICY_VERSION 由 w05-1 递增为 w04-1：绑定值变化即原批准失效（设计内建，非破坏）；
   递增时库中无 PENDING/APPROVED 审批（仅历史 CONSUMED），无实际失效影响。
2. **出站必经 PolicyPort**：每次模型调用前，网关按供应商类别构造 ActionProposal
   （tool=model_gateway、tool_version=w04-1、target=供应商域名、data_level=请求隐私级、
   params 仅绑定 model_id）并经 DefaultPolicy 评估；DENY → POLICY_DENIED 且零出站；
   NEEDS_APPROVAL → APPROVAL_REQUIRED（W04 不消费审批，模型出站审批流随工作图工单接入——
   如实标记）。私网推理 L1 自动放行；云出站 L3 按精确预授权放行。
3. **云出站精确预授权**：cloud_preauth_digests 从受信注册表按（供应商, 模型, 目标域名, public）
   生成 L3 预授权摘要放入 PolicyContext.preauthorized；未获准目标不在注册表 → 无摘要 →
   NEEDS_APPROVAL（且路由层 TARGET_NOT_AUTHORIZED 先行硬拒绝）。未来由 W07 授权存储接管生成入口。
4. **数据边界为路由层硬过滤（先于策略）**：secret 在网关入口即拒绝（SECRET_FORBIDDEN，
   禁止进入提示词）；云供应商只接受 public 请求；personal/confidential 永不路由到云
   （CLOUD_NOT_ALLOWED_FOR_LEVEL）；allowed_targets 空集 = 无显式授权 = 默认拒绝。
   策略评估是第二道防线（personal+云 → NEEDS_APPROVAL，confidential+云 → DENY）。
5. **三种模式**：private 仅私网候选且网关层硬约束不得回退云（不可用 → 延迟重试至
   PRIVATE_MODE_RETRY_LIMIT=3，超限 PROVIDER_UNAVAILABLE 并提示；工作图挂接后映射为
   W03 defer 中断）；auto 先数据边界过滤再按评测分/可用性排序，回退只在过滤后集合内；
   quality 评测最优在前，实际选用非首选时 degrade_reason 说明降级原因，strict_model
   指定型号不可用时停止（STRICT_MODEL_MISMATCH → NO_CANDIDATE）。
6. **上下文预算**：plan_context 纯函数先保留输出（预算的 30%，最低 256 token，覆盖 qwen4
   推理模型思维链——environment.md 实测 max_tokens 不足时 content 为 null）与工具 schema 空间
   （每条目 96 token），再依次加入目标、约束、项目摘要、证据、近期对话。用户约束永不静默截断：
   固定段超预算 → overflow=true，调用方失败并提示（TOKEN_BUDGET_EXCEEDED）；证据装不下记
   dropped_evidence 由调用方分页取回。token 估算口径：CJK ≈ 1 token、其余 ≈ 4 字符/token
   （仅预算用；计费以供应商 usage 为准）。
7. **错误映射与重试语义**：供应商 HTTP 细节在适配器层映射为 GatewayErrorCode
   （401/403 → PROVIDER_UNAVAILABLE 不可重试；429 → RATE_LIMITED；5xx/连接错误 →
   PROVIDER_UNAVAILABLE 可重试；超时 → TIMEOUT）。可重试错误按指数退避
   （基数 2 秒，sleep 可注入）重试；429 至多 RATE_LIMIT_RETRY_LIMIT=3 次后按次数停止。
   格式类错误（JSON 解析/schema 校验失败）修正最多一次（FORMAT_REPAIR_LIMIT=1），
   仍失败 INVALID_OUTPUT_FORMAT/TOOL_SCHEMA_INVALID 停止——不无限重试。
8. **工具提案双通道**：供应商原生 tool_calls → ToolProposal(native=True)；无原生工具调用时
   仅允许文本解析的 schema 验证动作提案（native=False），解析失败修正最多一次。
   提案一律经 tool_schema 验证后才可被工作图消费；网关本身不执行任何工具（W07 职责）。
9. **用量与价格**：compute_usage 按请求记录输入/输出/推理 token、耗时与费用；供应商缺失字段
   与未配置价格一律记 null（未知价格展示为「未知」，AT04 通过条件）。路由日志按请求一条
   （RoutingLogRecord），W04 以 JSONL 落盘（FileJsonlUsageSink，路径来自受信配置）；
   数据库持久化随可观测性工单（如实标记）。
10. **适配器与模拟器共用 wire 协议**：OpenAICompatibleAdapter 实现 OpenAI 兼容协议
    （/v1/chat/completions、SSE 流式、tools、response_format）；真实 Spark 与 HTTP 模拟器
    共用适配代码，模拟器以 httpx.MockTransport 注入（接口兼容性未证实时先行支持，
    Atlas-02 §M04）。密钥只以文件路径配置（api_key_file），配置、日志、错误信息中
    永不出现密钥明文。
11. **真实供应商接入现状（如实标记）**：Spark（myllmapi.naturedao.tech，qwen4 推理模型）
    为唯一真实供应商，W00 已探测六项能力通过（environment.md §3.1）；本环境无获准商业 API，
    云供应商仅以模拟器接入（ProviderSpec.simulated=true，探测结论标 simulated）。
    上下文上限与限流行为仍未验证（issue #3）：预算按保守口径设计，不做压测。

## 后果

- W04 交付能力目录（注册表 + 探测报告）、三模式路由、上下文预算、用量与错误映射、路由日志样例、
  供应商契约测试（模拟器全程 + Spark 真实调用一次可核查）。
- 工作图（W03）挂接模型网关在后续工单进行；W04 以端口 + 应用服务交付，不改变现有图行为。
- 模型出站审批消费（NEEDS_APPROVAL 路径）随工作图工单接入 W05 审批流；当前如实返回错误。
- 策略表版本递增使旧版本批准摘要失效——本库无待审批，无实际影响；后续再变更效果表仍须走 ADR。
