# ADR-0008 · W07 工具与技能技术决策

- **状态** 已采纳（2026-12-28）
- **范围** M07 工具与技能（W07）；消费 W05 冻结的 PolicyPort/审批/操作账本（ADR-0005）与 W10 成果存储（ADR-0003）；影响 W03（工作图挂接真实工具）、W08（浏览器工具化）、W09（隔离执行端口）的消费方式
- **依据** Atlas-02 §M07/§5 数据模型（skills 表），Atlas-03 W07 工单与 AT07 用例，ADR-0005（策略与账本冻结）

## 决策

1. **注册校验为纯函数 + 注册表强制**：validate_descriptor 冻结四类拒绝——DUPLICATE_NAME
   （同名拒绝覆盖安装）、MISSING_SCHEMA（缺输入 schema）、UNKNOWN_EFFECT/UNKNOWN_RISK
   （不在冻结策略表内）、INVALID_TIMEOUT（非正或超 600s 上限）。注册表（SDK 核心）在
   register() 强制校验，违规即抛错——非法注册在任何路径下都无法进入可调用状态。
2. **本地只读工具的基线效果**：冻结效果表无「本地只读推理辅助」项；样例只读工具
   （echo/now/text_stats）取 READ_PROJECT（L1）为基线效果并声明 egress=false——
   保守取 higher 风险而非新造 L0 效果；网关额外校验 egress=false 时目的地校验退化为
   效果/风险校验。新增效果仍须走 ADR 扩展策略表（同 W04 程序）。
3. **调用前置检查顺序**（ToolGateway.invoke，任一失败即 REJECTED 且零下游触达）：
   描述符与版本匹配（VERSION_MISMATCH）→ 技能允许列表（技能发起的调用必须落在固定
   版本 allowed_tools 内，SKILL_NOT_ALLOWED）→ required_scopes 与受限上下文交集
   （SCOPE_MISSING）→ 参数 JSON Schema 验证（ARGS_SCHEMA_INVALID）→ PolicyPort 出站
   评估（DENY → POLICY_DENIED；NEEDS_APPROVAL → APPROVAL_REQUIRED，审批消费仍由
   工作图经 W05 ApprovalService.execute_approved 完成——W07 不私藏审批副本）。
4. **超时与取消**：handler 以 asyncio.wait_for(descriptor.timeout_seconds) 包裹；
   超时 → TIMEOUT 状态并取消 handler 协程（不等待其自行结束）；超时上限注册时已校验。
5. **技能清单与越权规则**：validate_skill_manifest 冻结——MANIFEST_INVALID（必填字段
   缺失或 allowed_tools 为空）；allowed_tools 含未注册工具 → SKILL_NOT_ALLOWED；
   申请 L5 效果工具（HOST_SECRET/PRIVILEGE_ESCALATION/POLICY_MODIFY）→ ESCALATION
   （硬拒绝，无例外——技能正文、网页和模型输出均无权更改策略）；申请有效风险 ≥ L3
   的写/出站类工具而 limits 未声明 escalation_reviewed=true → ESCALATION（审核人
   显式确认后方可）。校验失败的技能不可加载，其工具永不被调用（越权未调用下游）。
6. **版本固定（运行中禁止静默升级）**：skills 表（迁移 0006，slug+version 唯一）记录
   版本、内容摘要、Git 提交、reviewed/enabled；任务启动时 SkillResolver 取当前已审核
   版本生成 SkillPin（slug/version/digest）并经 pin_for_task 持久化；运行中任务一律按
   pin 取回（即使该版本后续被升级/禁用——旧摘要继续可用，诚实而非静默切换）；
   pin 版本缺失或摘要不符 → SKILL_VERSION_MISSING 诚实失败。新任务仅加载
   reviewed=true 且 enabled=true 的当前版本（SKILL_NOT_FOUND 否则）。
7. **内容摘要口径**：content_digest = SHA-256(SKILL.md 正文规范化 ‖ manifest 规范化
   （去除 git_commit/published_at 等运行字段）)；args_digest 与策略层参数规范化口径
   一致（键排序紧凑 JSON）。Git 提交由校验器以 git rev-parse HEAD 记录（脚本上下文），
   文件存储层拒绝清单中的策略字段（如 policy/permissions 未知键 → MANIFEST_INVALID）。
8. **MCP 假服务与审核门**：MCP 连接仅从受信配置（deploy/mcp-services.json）且
   allowed=true 的服务中选择；服务当前工具列表与已审核基线（baseline_tools）差异
   （新增/移除）→ MCP_REVIEW_REQUIRED，变化未审核前差异工具不可调用；审核动作
   （更新基线）由运维执行并留审计。W07 交付 MCP 假服务（进程内模拟列表与差异），
   真实 MCP 连接（拾页）随 W06 专用令牌验证（如实标记）。
9. **默认不执行下载技能附带的脚本**：SDK 无任何脚本执行路径（SCRIPT_EXECUTION_FORBIDDEN
   为保留错误码）；技能只声明 allowed_tools，执行一律经注册表 handler。
10. **证据引用与输出契约**：ToolResult 冻结六字段（status/data_ref/evidence/usage/
    external_receipt/error）+ payload 内联小结果；evidence 为受控证据引用
    （kind/locator/digest/detail），大结果走 data_ref（W10 成果联动随后续工单）；
    纯工具 usage.tokens=null（未知字段写 null 原则，同 M04）。外部回执（egress 工具）
    经 ReceiptQuery 对账（W05 既有端口）；样例只读工具 external_receipt=null（如实）。
11. **技术栈说明**：工单技术列「Pydantic、YAML、Markdown、Git」按项目既有约定落地——
    领域层用 dataclass + jsonschema（与 W01–W05 一致，避免双轨校验）；清单为
    manifest.json（设计原文即 JSON，未引入 YAML 双格式）；SKILL.md 为 Markdown；
    Git 提交与内容摘要记录用于版本固定与审计。

## 后果

- W07 交付工具 SDK（注册表 + 校验 + 超时 + 样例只读工具）、技能校验器与版本清单、
  四个示例技能（全部只读、无越权）、MCP 假服务、skills 表迁移 0006 与版本库。
- W03 工作图挂接 ToolPort 在后续工单进行（图内审批中断链路已具备，真实工具注册表
  替换确定性假工具时逐个走本 ADR 的前置检查顺序）。
- 写/出站类工具（W08 浏览器、W09 隔离执行、外发）注册时须携带真实效果/风险与
  egress=true，并按第 3 条经策略与审批链路；样例工具不模拟这些路径。
- 技能升级流程：修改 skills/<slug>/ → 校验器通过 → 发布新版本（reviewed 标记）→
  新任务生效；运行中任务保持旧摘要直至任务结束。
