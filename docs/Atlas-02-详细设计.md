# Atlas 软件详细设计说明书

**文档 02 · v1.0 · 2026-12-27 · 待实施**  
读者为实现、测试和运维 Agent。范围见 [总体方案](Atlas-01-总体方案.md)，工单与验收见 [开发计划](Atlas-03-开发计划与验收.md)。本说明定义目标接口，示例地址与返回值均为契约样例。

## 1. 系统边界与依赖

单用户、多设备、模块化单体。入口进程只做认证、参数校验、命令入库、查询和事件分发。Worker 从数据库租用任务。Scheduler 只产生任务、发送通知及检查过期记录，不直接执行模型调用。外部网络访问经过模型、检索或工具适配器，模型不能直接取得凭据。

| 目录 | 所有者 | 允许依赖 |
|---|---|---|
| apps/api、apps/worker、apps/scheduler | 各入口负责人 | 应用用例、装配和配置 |
| atlas/domain | 架构负责人 | 标准库、Pydantic 数据模型，禁止依赖框架和网络 |
| atlas/application、atlas/ports | 领域模块负责人 | 领域对象、仓储与适配器接口 |
| atlas/graphs | 工作流负责人 | 应用接口、LangGraph，禁止自行访问模型和文件 |
| atlas/adapters | 集成负责人 | ports、外部 SDK、SQLAlchemy |
| apps/web、packages/contracts | React 与契约负责人 | 生成的 API 类型、组件和业务 hooks |
| skills、evals、tests、deploy、docs | 对应模块及集成负责人 | 版本化资产，禁止提交真实凭据、私人语料与生产快照 |

Python 3.12 为建议起点，使用 uv 管理锁文件。前端使用维护中的 Node LTS 与 pnpm，启用 TypeScript strict。W00 记录实际版本和支持周期，W01 固定工具链和容器镜像，禁止生产使用浮动 latest。先验证 LangGraph 与 PostgreSQL 检查点包、模型 SDK、React 与测试工具的兼容性。

## 2. 模块清单与责任边界

| 模块 | 技术栈 | 唯一写入责任或服务职责 |
|---|---|---|
| M01 身份与设备 | FastAPI、Argon2id、服务端会话 | 认证、CSRF、限流及设备撤销 |
| M02 任务与事件 | FastAPI、SQLAlchemy、SSE | 任务命令、状态约束、事件游标和并发版本 |
| M03 持久化执行 | LangGraph、PostgresSaver、asyncio | 工作图、检查点、租约与故障回收 |
| M04 模型网关 | Pydantic、HTTPX、供应商适配器 | 模型目录、结构化输出校验、用量与回退 |
| M05 策略与审批 | 纯 Python 策略、PostgreSQL | 出站检查、批准凭证、操作去重和审计 |
| M06 知识与记忆 | MCP 或内部 API、PostgreSQL | 权限过滤、引用、候选记忆与版本冲突处理 |
| M07 工具与技能 | Pydantic、YAML、Markdown、Git | 注册、输入输出约束、权限交集与版本固定 |
| M08 调研与浏览器 | 搜索 API、Playwright、隔离浏览器 | 抓取、提取、来源验证、去重和报告 |
| M09 开发与沙箱 | 独立执行节点、Python、Node、Git | 按任务隔离、资源限制、执行回执与清理 |
| M10 项目与成果 | 本地文件卷、PostgreSQL、SHA-256 | 项目隔离、原子发布、下载与版本管理 |
| M11 调度与通知 | croniter、zoneinfo、PostgreSQL outbox | 触发去重、补跑、站内通知和可选推送 |
| M12 交互客户端 | React、TypeScript、Vite、PWA | 路由、表单、实时更新、安装与无障碍 |
| M13 运维与评测 | Docker Compose、OpenTelemetry、pytest | 健康检查、指标、备份恢复与回归门禁 |
| M14 学习助手 | LangGraph 子图、nbformat、拾页适配器 | 分节、提问、判题、错题和学习进度 |

## 3. 核心对象与状态机

### 3.1 任务、运行和会话

- project 是权限与文件边界。个人收件箱作为默认项目。conversation 保存连续对话，message 保存角色、内容引用和可见性。
- task 表示一个目标。run 表示一次执行世代。检查点以 run.id 作为 thread_id，conversation_id 单独用于对话。暂停、恢复、故障接管沿用原 run，用户显式重跑创建关联的新任务，复用前必须重新评估所有外部动作。
- task.status 是客户端唯一状态源。run 保存检查点位置、尝试次数和租约。除提交端点外，更新命令必须验证任务版本。事务内更新状态、递增版本、追加事件和必要的 outbox 记录。
- 操作记录 operation 独立于检查点。图回放前先查操作账本。任务状态和 LangGraph 检查点不假定跨库事务原子性。接管时比对最后已提交步骤、产物清单和回执，再从安全边界恢复。

| 当前状态 | 事件与条件 | 下一状态 | 必须动作 |
|---|---|---|---|
| 无 | 创建并通过校验 | QUEUED | 写任务、运行和首条事件 |
| QUEUED、RETRY_WAIT 到期 | 获得租约 | RUNNING | 递增 fencing token，记录心跳 |
| RUNNING | 用户暂停 | PAUSING | 禁止启动新步骤，等待当前动作到安全点 |
| PAUSING | 已保存检查点 | PAUSED | 释放租约 |
| RUNNING | 需审批，或等待学生回答 | WAITING_APPROVAL 或 WAITING_INPUT | 持久化待办和中断，释放租约 |
| WAITING_APPROVAL | 批准且参数仍有效 | QUEUED | 保存单次授权，排队恢复 |
| WAITING_APPROVAL | 拒绝或到期 | CANCELLED | 撤销待办，保留草稿和原因 |
| PAUSED、WAITING_INPUT | 继续或提交合法输入 | QUEUED | 保存恢复载荷 |
| RUNNING | 已知暂时性错误且次数未超限 | RETRY_WAIT | 计算下次执行时间，释放租约 |
| RUNNING、PAUSING、CANCELLING | 外部结果不明 | NEEDS_REVIEW | 冻结动作，请求核对 |
| NEEDS_REVIEW | 核对已成功或确认未执行 | QUEUED 或 CANCELLED | 附证据，未执行的动作若再请求必须重新授权 |
| 非终态且未在核查 | 取消 | CANCELLING 或 CANCELLED | 在途操作停止后核对，空闲任务直接终止 |
| CANCELLING | 已处理在途结果 | CANCELLED | 记录无法撤销的已完成动作 |
| RUNNING | 所有必需验证通过 | SUCCEEDED | 提交成果清单，产生完成通知 |
| RUNNING、PAUSING、RETRY_WAIT | 不可恢复错误或超限 | FAILED | 持久化错误码及部分成果 |

SUCCEEDED、FAILED、CANCELLED 均为终态。重复相同命令返回已保存的结果，不同命令作用于过期版本返回 409。暂停或取消与工具提交竞争时，按锁定任务行后的提交顺序处理。调用已送出的动作不能宣称已撤回。NEEDS_REVIEW 只允许核查命令。

### 3.2 M02、M03 工作图执行算法

```mermaid
flowchart TD
  A["加载权限和任务"] --> B["检索允许的上下文"]
  B --> C["选工作流与生成计划"]
  C --> D["校验下一步和预算"]
  D --> E{"策略决定"}
  E -->|拒绝| F["停止并记录原因"]
  E -->|审批| G["持久化中断"]
  G -->|批准| D
  E -->|允许| H["查操作账本并执行"]
  H --> I["程序验证与证据检查"]
  I -->|还有步骤| D
  I -->|完成| J["发布成果清单"]
  I -->|结果未知| K["人工核查"]
```

1. 领取事务按 priority 降序、available_at 和 id 升序执行 FOR UPDATE SKIP LOCKED，写 lease_owner、lease_until、epoch 后提交。外部调用不得持有数据库事务。心跳 15 秒，租约 60 秒，回收扫描 15 秒。所有进度提交匹配 run_id、epoch 和当前租约，旧执行器提交被拒绝。
2. 使用跨进程数据库重任务槽位，浏览器和编译共享一个。先申请后启动，租约异常时先确认旧隔离实例已停止，再转移槽位。无槽位时延迟排队，禁止忙等。
3. 图状态字段为 task_id、run_id、graph_version、project_id、policy_version、plan、cursor、context_refs、tool_result_refs、remaining_steps、deadline、approval_ref、errors。大文件仅保存引用，不把密钥、整页 HTML 或任意执行对象序列化进状态。
4. 主图按 kind 分派 chat、research、knowledge、build、learn。复杂任务生成结构化步骤数组，每步包含 step_id、tool、args_ref、depends_on、success_check。校验无环、工具存在、参数合法。模型建议只能缩小允许范围。
5. 默认限制 20 次模型调用、30 个工具步骤、30 分钟活跃时间、两轮修复。等待人工不占活跃时间。连续三次相同工具参数且没有新增结果时退出并报告。临时只读调用最多重试两次，退避 2、8 秒加抖动，尊重 Retry-After。未知写入结果不得套用重试策略。
6. 将审批请求创建、interrupt、外部执行拆成独立节点。中断前写入采用稳定键。恢复消息由服务端生成，客户端不得直接传入任意图状态。检查点保留图版本，升级时旧任务沿用旧图或完成受测迁移。
7. 产物发布后进程崩溃，接管者以已提交清单为准补发唯一完成事件。租约过期时，纯计算恢复，已发出但无回执的写操作进入核查。进程崩溃也必须覆盖 PAUSING、CANCELLING 的回收分支。

参考 [LangGraph 持久化](https://docs.langchain.com/oss/python/langgraph/persistence) 与 [中断恢复注意事项](https://docs.langchain.com/oss/python/langgraph/interrupts)。

## 4. 功能模块设计

### M01 身份与设备

私网入口优先，反向代理只开放 HTTPS。管理员通过本机一次性初始化命令创建，无公开注册。密码用 Argon2id 存储。设备会话仅保存随机令牌摘要，浏览器使用 Secure、HttpOnly、SameSite=Lax Cookie。写请求检查同源和 CSRF 令牌，默认不跨域。连续五次失败后对账号与来源组合限速，记录审计。闲置 24 小时、绝对 7 天过期，敏感动作需要最近 10 分钟重新认证。注销和撤销立即失效，事件流每次心跳重新校验。即使只有一位用户，服务端仍校验资源归属和项目范围。

### M04 模型网关

端口为 ModelPort.generate(request) 和 stream(request)。输入含 purpose、message_refs、privacy、allowed_targets、tool_schema、output_schema、timeout、token_budget。输出含 text 或 validated_object、tool_proposals、provider、model_id、usage、price_version、finish_reason、request_id。模型地址来自服务端受信配置。

| 模式 | 候选集合 | 不可用时 |
|---|---|---|
| private | 私网批准的 Spark 模型 | 延迟重试，超限失败并提示，不自动转云 |
| auto | 先过滤数据边界，再按任务评测与可用性排序 | 只在同等授权集合内回退 |
| quality | 授权集合中该任务评测最优者 | 说明实际模型与降级原因，指定严格型号时停止 |

探测生成、流式响应、JSON、工具调用、视觉、上下文长度和限流行为，逐项记录实测能力。接口兼容性未证实时先支持 HTTP 模拟器。无原生工具调用时只允许经 schema 验证的动作提案，解析失败最多修正一次。上下文预算先保留输出和工具空间，再加入目标、约束、项目摘要、相关证据和近期对话。过长证据分页取回，不静默截断用户约束。按请求记录输入输出 token、耗时和费用，未知字段写 null。

### M05 权限、审批与操作账本

数据等级从低到高为 public、personal、confidential、secret。衍生内容继承所有输入中最高限制，项目权限取交集。secret 仅由凭据代理用于认证，禁止进入提示词、事件流、日志或技能目录。personal 默认私有，只有用户对具体脱敏副本确认目标和范围后才可外发。confidential 限指定私有环境。检查覆盖模型、检索词、向量化、重排、网页表单、文件上传和通知。

| 级别 | 示例 | 服务端决定 |
|---|---|---|
| L0 | 已开启公开调研的公开查询 | 限域名和请求频率自动执行 |
| L1 | 读取项目授权文件、允许处理的知识段落 | 校验项目和处理权限后允许 |
| L2 | 写工作区草稿、离线隔离测试 | 配额内自动，记录结果 |
| L3 | 下载依赖、修改已有分支、登录业务站点 | 精确预授权或单次批准 |
| L4 | 外部发送、发布、删除原件、确认写入拾页 | 单次审批与重新认证 |
| L5 | 读取宿主密钥、提权、修改策略 | Agent 路径硬拒绝 |

策略计算顺序为硬拒绝、项目/数据/目的地校验、工具允许列表、风险分级、预算、授权匹配。默认拒绝。动作摘要绑定 owner、task、step、tool_version、规范化参数、目标、内容校验值、policy_version 和有效期。审批展示可读差异及影响，默认有效 24 小时。任何绑定值变化导致原批准失效。批准时和执行前各检查一次。

操作键由任务、逻辑步骤、工具和意图版本确定，重试保持不变。在同一事务中校验租约、消耗批准并唯一插入 PREPARED。发送前提交 DISPATCHED。收到可信回执后写 CONFIRMED。已知未发送可标记 NOT_SENT，其他不确定结果写 UNKNOWN。下游支持幂等键时传递同一键，优先查询回执。无确认能力时禁止自动重复。审计仅保存摘要和受控证据引用。

### M06 知识与记忆

端口提供 search、get_block、get_document、create_inbox_note。现有拾页连接能力需在目标环境验证。适配器将结果映射为 doc_id、rev、block、title、excerpt、citation、processing_allowed。引用形如 `kb://personal/{doc_id}/v{rev}/b{block}`。检索命中不代表获准送入模型。权限元数据缺失时仅向有权用户展示受限结果，不将内容加入模型上下文。

1. 先按项目和权限过滤，再做关键词检索。最多取 20 条，按文档版本和段落去重，首轮最多 6 段。授权语料可在后续加入语义召回。
2. 生成答案前回读引用和版本。版本不一致时重新获取或注明变化。无证据时说明无法确认。
3. 笔记草稿展示来源、标题、正文和标签。客户确认后创建收件箱条目，默认 rag=false、inbox=true，返回文档 ID 和版本。首版不自动更新或删除原文。
4. 记忆候选带项目、来源、置信依据、有效期。用户确认后可召回。更正采用 supersedes_id，撤销后立即排除并清除派生缓存。删除时列出检查点、备份到期与原始资料的独立保留范围。

### M07 技能与工具

每个技能位于 skills/<slug>/SKILL.md，包含 name、description 与操作步骤。Atlas 单独保存 manifest.json，列明 version、allowed_tools、input_schema、output_schema、checks、limits。按名称和简介筛选后再加载正文。记录 Git 提交和内容摘要，运行中禁止静默升级。技能正文、网页和模型输出均无权更改策略。

工具描述包含 name、version、JSON Schema、effect、risk、timeout、egress、required_scopes。ToolPort.invoke 接收已批准的 ToolCall 和受限上下文，返回 status、data_ref、evidence、usage、external_receipt、error。注册时拒绝重名、缺 schema 或未知风险。MCP 连接仅从已配置服务中选择，工具列表和参数变化需审核。默认不执行下载技能附带的脚本。

### M08 调研与浏览器

公开查询生成关键词，优先官方 API 或 HTTP 获取。动态页面才启用 Playwright。规范化 URL、跟随受限重定向、按正文摘要去重。每条证据保存 URL、标题、抓取时间、发布日期（可空）、引用片段和支持的结论。报告区分事实、推断与缺口。关键事实至少有一条可回溯证据。确定性检查引用存在、可定位，人工抽检语义支持。来源冲突并列呈现，全部失败时任务失败。

浏览器在隔离节点以非特权用户运行，开启浏览器沙箱。每任务独立临时配置。公开浏览器无用户 Cookie。网络代理在 DNS 解析、重定向和子资源请求时拦截回环、内网、链路本地与云元数据地址，禁止任意协议、任意文件下载和自动登录。个人站点另设受限配置，首版自动化限公开页面的读取、搜索、翻页、截图。写入动作走单独策略。测试页面走独立测试网络白名单。

### M09 编程与隔离执行

执行端口为 submit(job)、status(job_id)、cancel(job_id)、collect(job_id)。输入为短期任务凭证、只读输入清单、允许的运行镜像、参数数组和资源限额。独立隔离虚机或通过验证的沙箱接收任务，禁止向生成代码暴露宿主 shell、Docker socket、数据库、用户目录或云端凭据。普通容器单独使用不作为运行不受信代码的充分隔离。无合格执行节点时返回 SANDBOX_UNAVAILABLE。

初始配额为 1 vCPU、1 GiB、128 进程、1 GiB 临时磁盘、单次执行 120 秒，输出各限 1 MiB。默认断网，依赖在独立受限阶段从批准源按锁文件准备。验证以退出码、预置测试、产物存在性和浏览器断言为准。两轮修复后仍失败，保留失败记录。取消或超时终止进程树并销毁临时环境。生成 Demo 在独立源上预览，不继承控制台会话。

### M10 项目与成果

上传默认单文件 25 MiB。校验类型、大小、内容头和访问权限。文件名仅作展示，服务端生成 object_key。拒绝路径穿越、符号链接逃逸及超限压缩包。先写临时文件，计算 SHA-256，原子移动后登记清单。数据库提交失败的孤立文件由延迟回收作业核对。下载按 artifact_id 鉴权并设置附件响应，禁止直接映射文件卷。项目保存 README、需求、关键决策、源码版本、测试记录和下次续接点。导出清单不含密钥、运行令牌或浏览器会话。

### M11 调度与通知

配置保存 cron 五字段、IANA 时区、下一次 UTC、工作流模板、启停与错过策略。每 15 秒扫描到期项，锁行并在同一事务插入唯一触发记录、任务并更新 next_at。默认停机后仅补最近一次，超过 24 小时记为跳过。夏令时缺失时间跳过，同一本地时刻重复仅触发一次。文件事件按来源和 event_id 去重，首版支持确认上传后触发，不任意监视宿主目录。任务完成、待批、失败和核查进入站内消息。外部推送可选，只含通用提醒和需鉴权链接。通知失败独立重试，禁止重跑业务任务。

### M12 React Web 与手机 PWA

- React Router 管理路由，TanStack Query 管理服务端缓存，React Hook Form + Zod 处理表单，CSS Modules 与 CSS 变量维护主题。请求类型由 OpenAPI 生成。组件局部状态使用 hooks。禁止在前端配置供应商密钥。
- 同源 EventSource 订阅任务。以 task_id 和 seq 去重。发现缺口时先补历史，再刷新查询缓存。网络重连后重新读取任务状态。审批采用服务端回执，不做乐观成功。版本冲突强制展示新内容。
- PWA 提供 manifest、图标和静态外壳缓存。Service Worker 绕过 API、成果、审批和事件流。退出时清空查询缓存，离线只展示离线提示，禁止排队发送批准。移动端浏览器关闭后任务由服务器继续，站内消息在下次打开时读取。后台推送另行配置。

| 路由 | 组件与交互 | 异常或边界 |
|---|---|---|
| /login、/ | LoginForm、DailySummary、PendingActions | 过期重新登录，故障服务单独标示 |
| /chat | Composer、AttachmentPicker、PrivacySelector | 展示实际模型与可用权限，禁止重复提交 |
| /tasks、/tasks/:id | TaskList、Timeline、StepSummary、ApprovalPanel、Artifacts | 可暂停、取消、核查和续答，仅显示可审计摘要 |
| /projects/:id | ProjectHistory、RevisionList、Downloads | 已失效链接给出原因，预览隔离 |
| /knowledge、/learn | CitationDrawer、NoteDiff、LessonProgress | 标明来源版本、受限引用与未确认笔记 |
| /skills、/models | SkillVersions、CapabilityMatrix、UsageTable | 首版只读目录和当前配置，敏感参数不下发 |
| /schedules、/settings | ScheduleEditor、DeviceSessions、ServiceHealth、Inbox | 显示下三次触发时间和时区，撤销设备二次确认 |

每个列表有加载、空态、失败、重试和分页。360 px 手机单栏，桌面双栏，操作按钮最小 44 CSS px，键盘可达，焦点可见，状态不只用颜色表示。Markdown 禁用原始 HTML，并清洗链接。应用拒绝内联执行生成内容。

### M13 运维与评测

部署单元为 proxy、api、worker、scheduler、postgres。隔离执行节点与模型主机独立寻址。日志采用 JSON，包含 trace_id、task_id、run_id、step_id、duration_ms、status、error_code。默认不记录原始提问、正文、Cookie 或密钥。事件仅描述动作、证据和结果。指标覆盖队列深度、租约回收、节点失败率、模型等待、费用、重复拦截、审批耗时、磁盘和内存。默认本地保存，不启用外部追踪。

每日异机加密备份数据库、成果清单、对应不可变文件、技能和去密配置。备份期间冻结清理，按数据库快照导出完整引用集，验证校验值。保留 7 个日备和 4 个周备作为初始策略。每月隔离恢复，禁止恢复环境发送真实通知或重新执行外部动作。恢复后先核对所有 DISPATCHED、UNKNOWN 和运行中任务，撤销旧会话，再开放流量。运行日志 14 天、事件 30 天、审计摘要 90 天为建议值，个人成果保留至主动归档或删除。

### M14 学习助手

导入 Markdown 或 ipynb，读取章节、Markdown 和代码文本，忽略已嵌入执行输出及活动内容。按章节建立 lesson_id 和材料版本。先讲目标，再给例子和一道练习。等待输入时释放租约，提交答案后恢复。客观题使用参考答案或获准沙箱测试，开放题使用评分要点并注明不确定项。记录章节、尝试、错题、下一节和材料版本。用户可跳过、重学或更改进度。材料发生变化时显示差异并确认进度映射。

## 5. 数据设计

使用 PostgreSQL。应用表位于 app，检查点由 LangGraph 适配包在独立 schema 管理。主键默认 UUID，时间为 timestamptz，计费为 numeric，JSONB 均带 schema_version 并由 Pydantic 校验。下表省略通用 id、owner_id、created_at、updated_at。跨项目外键需校验归属。机密正文与摘要分开授权。

| 表 | 关键列 | 约束与索引 |
|---|---|---|
| users、sessions | login、password_hash / device、token_hash、expires_at、revoked_at | login 和 token_hash 分别唯一 |
| projects、conversations、messages | project_id、conversation_id、role、content_ref、privacy、seq | conversation_id + seq 唯一 |
| tasks | project_id、kind、goal_ref、status、version、privacy、priority、available_at、parent_id | status + available_at + priority，project_id + created_at |
| runs | task_id、graph_version、epoch、lease_owner、lease_until、checkpoint_ref、attempt、remaining_steps | task_id 活动运行部分唯一，lease_until 索引 |
| task_events | task_id、seq、type、payload、trace_id | task_id + seq 唯一，按任务事务内递增 |
| idempotency_keys | owner_id、route、key、request_hash、response_ref、expires_at | owner_id + route + key 唯一，至少保留 7 天 |
| approvals | task_id、intent_hash、policy_version、expires_at、decision、consumed_at、version | 待批意图部分唯一，状态 + 到期索引 |
| operations | op_key、intent_hash、state、approval_id、receipt_ref、epoch | op_key 唯一，非空 approval_id 唯一 |
| artifacts、sources | task_id、project_id、object_key、mime、sha256、size / locator、rev、block、excerpt_ref | object_key 唯一，task_id 索引 |
| memories、lessons | project_id、state、source_ref、supersedes_id、expires_at / material_rev、chapter、progress | 项目 + 状态，课程进度版本控制 |
| schedules、triggers | cron、timezone、next_at、enabled / source_id、fire_key、task_id | enabled + next_at，source_id + fire_key 唯一 |
| notifications、outbox | event_id、channel、status、attempt、next_at、read_at | event_id + channel 唯一 |
| model_calls、audit | task_id、model、usage、cost、latency / actor、action、target、outcome、trace_id | task_id + created_at，审计角色禁止普通更新 |
| skills、resource_slots | slug、version、digest、enabled / slot_name、run_id、epoch、lease_until | slug + version 唯一，slot_name 唯一 |

Alembic 迁移先扩展后收缩，应用启动检查 schema 版本。检查点初始化由单次迁移任务执行。不可逆变更前做可恢复快照，先在脱敏数据上演练。业务删除走引用检查和清理清单，不级联误删共享成果。

## 6. API 与事件契约

根路径 /api/v1。JSON 使用 snake_case，时间 RFC 3339 UTC。分页为 cursor、limit（默认 20，最大 100），返回 items、next_cursor。除登录与最小存活探针外均需身份。写请求除登录外校验 CSRF，产生副作用的 POST 带 Idempotency-Key。相同键与内容重放原结果，异内容 409。先核验当前访问权再读幂等记录。变更已有资源带 If-Match 版本，成功返回新 ETag。所有写入按鉴权范围确定 owner。

| 方法与路径 | 输入 | 输出与行为 |
|---|---|---|
| POST /sessions、GET /sessions、DELETE /sessions/{id} | 登录信息或设备 ID | 设置会话 Cookie，返回 CSRF、设备列表或 204 |
| POST /projects、GET /projects/{id}、GET /projects | name、privacy | 项目及进度摘要 |
| POST /uploads、GET /artifacts/{id}/download | multipart、project_id 或成果 ID | 201 文件引用或鉴权下载 |
| POST /tasks、GET /tasks、GET /tasks/{id} | 见样例，支持 status 和 project_id 筛选 | 202 或任务快照，含当前版本、最新 seq、可用动作 |
| POST /tasks/{id}/commands | action 为 pause、resume、cancel、reply、reconcile、rerun，附 input_ref 或核查证据 | 202 状态或新任务 ID，非法转换 409 |
| GET /tasks/{id}/events | after 或 Last-Event-ID | text/event-stream，15 秒心跳 |
| GET /approvals、POST /approvals/{id}/decision | decision、intent_hash、comment | 待办列表或已记录的批准/拒绝，已过期 410 |
| GET /conversations/{id}/messages、GET /lessons/{id} | 分页或课程 ID | 消息历史或进度，聊天和课程输入统一经任务入口 |
| POST /knowledge/search、GET /sources/{id} | project_id、query、limit | 已授权结果或引用详情，禁止在 URL 中传私密查询词 |
| GET /memories、PATCH /memories/{id}、DELETE /memories/{id} | state、内容版本或撤销 | 确认、更正、删除结果及保留说明 |
| POST /schedules、GET /schedules、PATCH /schedules/{id} | cron、timezone、template、enabled | 定时配置和下三次触发时间 |
| GET /notifications、PATCH /notifications/{id} | read | 站内提醒列表或已读状态 |
| GET /models、GET /skills、GET /usage、GET /health | 允许的筛选参数 | 脱敏能力、版本、费用和服务状态 |

创建任务样例，项目 ID 为示意 UUID。公开调研明确授权公开网络读取，模型仍可限制在私有端。

```json
{
  "project_id": "11111111-1111-4111-8111-111111111111",
  "kind": "research",
  "goal": "整理本周 LangGraph 官方文档变化并附出处",
  "privacy": "public",
  "model_mode": "private",
  "requested_scopes": ["web.public.read", "workspace.write"],
  "attachment_ids": [],
  "limits": {"max_steps": 12, "active_seconds": 900}
}
```

```json
{
  "id": "22222222-2222-4222-8222-222222222222",
  "status": "QUEUED",
  "version": 1,
  "last_seq": 1,
  "events_url": "/api/v1/tasks/22222222-2222-4222-8222-222222222222/events"
}
```

请求范围只表示申请，服务端取与授权策略的交集。缺少必需范围时拒绝并说明。goal 长度 1–16000 字符。客户端限额不得超过服务端上限。kind 对应选项用 Pydantic 判别联合，learn 需要材料引用，build 需要项目，续聊可传 conversation_id。

事件为 task.created、task.status、step.started、step.finished、approval.requested、input.requested、artifact.ready、task.finished。id 使用任务内 seq。先补历史再按序读取，数据库通知仅作唤醒。游标早于保留期时返回 reset 事件并关闭，客户端取快照重建。模型增量文本为非持久预览，最终消息以已保存版本为准。

```text
id: 8
event: task.status
data: {"seq":8,"version":4,"status":"WAITING_APPROVAL","trace_id":"demo-01"}

```

错误体为 code、message、trace_id、retryable、details。400 参数错误，401 会话失效，403 权限不足，404 不可见资源，409 版本或幂等冲突，410 到期，413 上传过大，422 结构验证失败，429 限流，503 依赖不可用。异步任务故障记录业务错误码，如 MODEL_UNAVAILABLE、POLICY_DENIED、UNKNOWN_EFFECT、BUDGET_EXCEEDED、SOURCE_MISSING。禁止向客户端返回堆栈或原始供应商错误正文。

## 7. 部署、回退与扩展

1. 配置 DATABASE_URL、SPARK_BASE_URL、SPARK_MODEL、KB_ENDPOINT、EXECUTOR_ENDPOINT、PUBLIC_ORIGIN、TZ、ARTIFACT_ROOT 和密钥文件引用。缺少可选集成时显示未配置，生产禁止自动启用模拟器。
2. 私网内仅入口代理接收用户连接。数据库只允许应用网络。Spark、拾页和执行器分别配置受限身份。SSE 路径禁用代理缓冲，超时长于心跳。
3. 按数据库、迁移、API、Worker、调度器、代理启动。/livez 只表明进程存活，/readyz 检查数据库和迁移。模型断线应显示降级并保持任务查询可用。
4. 发布前暂停新派发，等待安全点并备份。发布后执行登录、任务、审批、下载和恢复冒烟测试。异常则停派发、切回兼容旧镜像、核对写入账本，必要时在隔离库恢复并人工对账。禁止直接用旧快照覆盖新写入。
5. APK 复用 packages/contracts 和无 DOM 业务逻辑，采用 React Native + Expo。凭据放入系统安全存储，推送只唤醒应用，审批仍在线核验。远程桌面未来使用独立设备代理、短期凭证与用户可见停止按钮。

相关工程资料包括 [React](https://react.dev/)、[TanStack Query](https://tanstack.com/query/latest)、[Agent Skills](https://agentskills.io/)、[MCP 安全建议](https://modelcontextprotocol.io/specification/latest/basic/security_best_practices)、[Playwright 隔离说明](https://playwright.dev/docs/docker) 和 [OWASP 工具权限](https://genai.owasp.org/agentic-applications-2026/asi02-tool-misuse-and-exploitation/)。
