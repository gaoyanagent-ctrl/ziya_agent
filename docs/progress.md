# 项目进度

**项目** Atlas（ziya）个人 AI Agent ・ **基线** Atlas-01/02/03 v1.0（2026-12-27）
**当前阶段** W00–W18 全部完成；W19 多轮对话（记忆与流式）已交付
（图编排第三批，2026-12-29）；W20 开发审查第一批修复已交付
（A01/A02/A03/A06/A09，2026-12-29）；W20 第二轮复查修复已交付
（B01/B02/B04，2026-12-30）。生产切换与 E01–E06 用户验收待用户授权。

## 阶段状态

| 阶段 | 内容 | 状态 |
|---|---|---|
| S0 可行性 | W00 环境核查与基线 | ✅ 完成（2026-12-27） |
| S1 可运行骨架 | W01 身份、W02 任务事件、W10 成果、W12 骨架、W13 CI | ✅ 完成（W01/W02 2026-12-27；W10/W12 骨架/W13 起步 2026-12-28） |
| S2 受控执行 | W03 持久化、W04 模型网关、W05 策略审批、W07 工具技能 | ✅ 完成（W05/W03/W04/W07 均 2026-12-28） |
| S3 四类执行能力 | W06 知识、W08 调研、W09 沙箱、W11 调度 | ✅ 完成（W09/W06/W11/W08 均 2026-12-28） |
| S4 用户工作流 | W12 完整、W14 学习助手 | ✅ 完成（W12/W14 均 2026-12-28） |
| S5 交付 | W13 汇总、W15 发布验收 | ✅ W13/W15 交付包完成（2026-12-28）；用户验收与生产切换待授权 |

## 工单状态

| 工单 | 模块 | 依赖 | 状态 | 备注 |
|---|---|---|---|---|
| W00 | 环境核查 | — | ✅ 完成 | 产出 environment/integration-matrix/ADR-0001/.env.example/夹具清单 |
| W01 | 身份与设备 | W00 | ✅ 完成 | 验收记录 docs/acceptance/W01-AT01.md；提交 a43e392 |
| W02 | 任务与事件 | W01 | ✅ 完成 | 验收记录 docs/acceptance/W02-AT02.md；提交 5eff80a；契约快照 docs/contracts/openapi.json |
| W10 | 项目与成果 | W01 | ✅ 完成 | 验收记录 docs/acceptance/W10-AT10.md；ADR-0003；契约快照已更新 |
| W12 | 交互客户端 | W02 契约 | ✅ 完整完成 | 骨架：W12-AT12-skeleton.md/ADR-0004；完整：docs/acceptance/W12-AT12-full.md/ADR-0013；web 测试 47 项 |
| W13 | 运维与评测 | W01 起步 | ✅ 完成 | CI 起步 W13-ci-start.md；全量：docs/acceptance/W13-AT13.md；ADR-0015；备份/恢复演练/指标/压测基线/运行手册/部署单元 |
| W05 | 策略与审批 | W02 | ✅ 完成 | 验收记录 docs/acceptance/W05-AT05.md；ADR-0005；提交 a7506b7；PolicyPort 已冻结（W04/W07 前置就绪） |
| W03 | 持久化执行 | W02 | ✅ 完成 | 验收记录 docs/acceptance/W03-AT03.md；ADR-0006；故障注入脚本 18/18；issue #20/#21 已修复 |
| W04 | 模型网关 | W01、W05 端口 | ✅ 完成 | 验收记录 docs/acceptance/W04-AT04.md；ADR-0007；能力探测报告 + 路由日志样例；Spark 四项真实通过 |
| W07 | 工具与技能 | W05、W10 | ✅ 完成 | 验收记录 docs/acceptance/W07-AT07.md；ADR-0008；版本清单 docs/examples/w07-skills-version-manifest.json；四示例技能 + MCP 假服务审核门 |
| W11 | 调度与通知 | W02、W05 | ✅ 完成 | 验收记录 docs/acceptance/W11-AT11.md；ADR-0011；AT11 全场景真实 PostgreSQL 验证 + worker 进程冒烟 |
| W06 | 知识与记忆 | W04、W05、W10 | ✅ 完成 | 验收记录 docs/acceptance/W06-AT06.md；ADR-0010；拾页写路径真实联调通过（恰好一条可丢弃笔记） |
| W09 | 开发与沙箱 | W03、W07、W10 | ✅ 完成 | 验收记录 docs/acceptance/W09-AT09.md；ADR-0009；五夹具真实 Docker 验证；真实隔离节点待 issue #6 |
| W08 | 调研与浏览器 | W03、W04、W07、W09 | ✅ 完成 | 验收记录 docs/acceptance/W08-AT08.md；ADR-0012；搜索 API 未授权（#7）与真实浏览器（#26）模拟先行，子图 Worker 挂接待落地（#27） |
| W14 | 学习助手 | W03、W06、W09 | ✅ 完成 | 验收记录 docs/acceptance/W14-AT14.md；ADR-0014；图编排挂接待落地（#29） |
| W15 | 发布与验收 | W01–W14 | ✅ 交付包完成 | docs/acceptance/W15-release.md（AT/E/Q 汇总 + 发布回滚 + 交付清单）；用户验收与生产切换待授权 |
| W16 | 模型配置（M04 扩展） | W04 | ✅ 完成 | 验收记录 docs/acceptance/W16-AT16.md；ADR-0016；供应商管理 + 用途路由 + 路由日志 + ModelsPage 真实接入；worker 运行时消费待图编排批次（#31） |
| W17 | 对话真实执行（图编排第一批） | W03、W04、W16 | ✅ 完成 | 验收记录 docs/acceptance/W17-AT17.md；ADR-0017；w17-chat 对话图 + kind 分派 + Worker 常驻 + SSE step 修复；多轮/流式待 #32，其余 kind 分派待图编排后续批次 |
| W18 | 调研子图分派（图编排第二批） | W08、W17 | ✅ 完成 | 验收记录 docs/acceptance/W18-AT18.md；ADR-0018；research → w08-research 分派 + 搜索诚实失败策略（#7）+ 报告摘要 step 回写；learn/build/knowledge 分派待后续批次 |
| W19 | 多轮对话（图编排第三批） | W17、W04 | ✅ 完成 | 验收记录 docs/acceptance/W19-AT19.md；ADR-0019；w19-chat 对话图（检查点记忆 + 流式 delta）+ conversation_id 会话 API + 对话页升级；会话列表/逐 token 渲染待 #34 |
| W20 | 开发审查修复（第一批） | 审查 2026-12-29 | ✅ 第一批交付 | 交接文档《Ziya-开发完成情况审查与修复交接-2026-12-29》§6；提交 cd7b82f；A01/A02/A03/A06/A09 已修复并回归（AT20 集成 10 项）；A04/A05/A07/A08/A10/A11 待后续工单与授权（#35） |

## W00 阶段报告（2026-12-27）

**交付物**：docs/environment.md、docs/integration-matrix.md、docs/adr/0001-runtime.md、
.env.example、docs/fixtures-inventory.md、docs/development-order.md、仓库骨架与设计基线入库。

**结论**：
1. Spark 模型 API 六项能力（对话/流式/工具/JSON/embeddings/OCR）全部真实通过；
   确认为 qwen4 推理模型，上下文上限与限流行为未知（已登记问题）。
2. 拾页 MCP 读路径真实通过，能力清单与引用格式已确认；写路径留待 W06 验证。
3. 依赖兼容：LangGraph 检查点链路需 psycopg[binary]，已在 ADR-0001 固化。
4. 隔离节点、商业模型/搜索、HTTPS 入口缺失，均按文档回退路径处理，不阻塞 S1。
5. 本机为共享服务器且非文档假设的 8 GB 云电脑；容量门禁需目标机重测。

**回归**：W00 无代码变更，回归不适用；仓库初始化后首次提交即基线。

## W01 阶段报告（2026-12-27）

**交付物**：apps/api（FastAPI 入口、契约错误体、会话与健康路由、管理员 CLI）、
atlas 领域/应用/端口/适配器四层（M01 全链路）、Alembic 初始迁移、
部署骨架（compose/Dockerfile/Caddyfile 模板）、Makefile 与密钥扫描脚本、
单元测试 27 项 + 集成测试（AT01）11 项、验收记录 docs/acceptance/W01-AT01.md。

**回归**：make ci 全绿（lint/格式/mypy/单元 27/集成 11/密钥扫描）；
证据 docs/acceptance/evidence/2026-12-27-W01-regression.log。

**要点**：
1. 会话仅存 SHA-256 摘要；CSRF 绑定会话摘要；登录限速 5 次失败/15 分钟窗口；
   管理员仅本机 CLI 初始化，无公开注册；口令只走 stdin。
2. AT01「两个浏览器」以双 TestClient Cookie 罐模拟；真实设备复测随 W12/W15（验收记录已标记）。
3. AT01 事件流心跳关闭依赖 W02 SSE，移交 AT02（验收记录已标记）。
4. 依赖安装改用清华镜像（PyPI 官方源本机极慢，问题 #12）；uv.lock 已提交。
5. starlette 1.x API 适配（问题 #13）。

## W02 阶段报告（2026-12-27）

**交付物**：任务领域状态机（atlas/domain/task.py，12 状态/6 命令/内部转换表）、
任务应用服务（幂等创建、命令版本控制、事务发件箱、SSE 事件服务）、
路由（创建/列表/快照/命令/事件流）、迁移 0002（projects/tasks/runs/task_events/idempotency_keys）、
模拟 Worker（apps/worker/mock_worker.py）、OpenAPI 快照 + contract-check 门禁、
ADR-0002 契约冻结决策、SSE 样例、状态机参数化单元 71 项 + AT02 集成 7 项。

**回归**：make ci 全绿（单元 98 + 集成 18 + 契约检查 + 密钥扫描）；
证据 docs/acceptance/evidence/2026-12-27-W02-regression.log。

**要点**：
1. AT02 全部操作通过：同键并发 20 次仅 1 任务；异内容/旧版本 409；断线重连按序补取 5 条无重复；终态不可继续。
2. 诚实标记：事件由模拟 Worker 入口驱动（真实执行 W03）；SSE 经 TestClient 验证（真实 HTTP/浏览器 W13）；
   reset 分支待事件修剪（W13）。
3. 技术决策集中于 ADR-0002（幂等重放语义、rerun 终态限定、默认项目、SSE 参数、索引补充等 12 条）。
4. 踩坑记录：集成测试同步函数调用 async 服务方法未 await 导致 SSE 测试挂起，已修复（asyncio.run 驱动）。

## W10 阶段报告（2026-12-28）

**交付物**：存储端口（atlas/ports/storage.py）与本地文件卷适配器、成果/资料仓储与迁移 0003
（artifacts、sources、项目名唯一索引）、上传/鉴权下载/项目清单/导出/项目建立 API、
孤立文件回收作业（apps/worker/orphan_reclaim.py）、单元 59 项新增、集成 16 项新增（AT10）、
ADR-0003、验收记录 docs/acceptance/W10-AT10.md、OpenAPI 契约快照更新、
Compose 成果卷（atlas-artifacts）。

**结论**：
1. AT10 全部操作与通过条件在真实 PostgreSQL + 真实文件卷上验证通过：同名多版本可追溯、
   并发同键只登记 1 个、路径穿越与越权被拒、26 MiB → 413、导出哈希一致、
   回收不损坏已登记文件。
2. 新唯一索引 (owner_id, name) 暴露 ensure_default 并发竞态——保存点插入 + 冲突重读修复，
   AT02 并发用例复验通过（技术决策见 ADR-0003 第 8 条）。
3. 安全边界：object_key 白名单用 \Z 防末尾换行；文件名拒绝路径分隔符/点段/控制字符；
   存储适配器根目录逃逸二次防御；下载禁缓存 + nosniff；导出与响应不泄露 object_key/卷路径。
4. 诚实标记：真实 HTTP multipart 上传下载待 W13 复测（类比 issue #15）；浏览器体验待 W12；
   登记失败为故障注入模拟；分片上传与容量压测超出本工单（ADR-0003 第 11 条）。
5. 踩坑记录：测试中未关闭的 DB 会话以 idle-in-transaction 持锁阻塞后续 TRUNCATE
   （已在夹具中显式关闭）；TestClient 默认重抛服务端异常，故障注入测试需 pytest.raises 捕获。

## W12 骨架阶段报告（2026-12-28）

**交付物**：apps/web 前端骨架（Vite 8 + React 19 + TS7 严格模式 + react-query 5 + react-router 8）、
MSW 模拟后端与组件测试 9 项、API 客户端（CSRF/幂等键/SSE）、后端 SPA catch-all 挂载
（/api/ JSON 404 契约不变）、集成测试 3 项（test_web_spa.py）、Makefile web-* 目标、
ADR-0004、验收记录 W12-AT12-skeleton.md、dev-services.sh 启动行损坏修复。

**结论**：
1. 骨架验收通过：组件测试 9/9（MSW 模拟，如实标记）、tsc 零错误、生产构建成功、
   SPA 经真实 TestClient 与公网真实 HTTP 验证（ziya.naturedao.tech 同源服务）、
   后端 make ci 全绿（单元 157 / 集成 37 / 契约快照未变）。
2. 技术决策集中于 ADR-0004（npm 替代 pnpm、TS7 与 openapi-typescript 隔离生成、
   sessionStorage CSRF、uvicorn 同源 serving SPA、MSW 优先、PWA 仅 manifest 等 9 条）。
3. 诚实标记未验证：浏览器真实 E2E（Playwright）、真实设备 360×800/1440×900、
   PWA 安装与离线用例——均随 W12 完整阶段（S4）补做。
4. 踩坑记录：openapi-typescript 7.13 JS API 与 TS7 不兼容（issue #18，隔离 TS5 生成规避）；
   dev-services.sh 启动行残留损坏字符（历史 heredoc 事故，本分支修复）；
   vitest 中使用 useParams 的页面组件必须包在匹配路径的 Routes 内渲染，否则参数为空。

## W13 CI 起步阶段报告（2026-12-28）

**交付物**：make ci 序列重排（密钥扫描前置，新增 test-migration 与 web-* 门禁，web 目标带
node_modules 守卫）、空库迁移与升级测试 3 项（tests/integration/test_migrations.py，
隔离空库从零 upgrade head + 幂等 + 删库重建）、GitHub Actions 工作流（.github/workflows/ci.yml，
锁文件复现 → make ci）、验收记录 W13-ci-start.md、证据日志。

**结论**：
1. Atlas-03 §7 的 PR 检查顺序已固化：锁文件复现 → 静态检查与密钥扫描 → 单元测试 →
   空库迁移和升级测试 → 契约检查 → 模拟端到端（MSW 组件级）→ 集成测试全量；本地全绿
   （单元 157 / 迁移 3 / 集成 40 / web 9 项）。
2. 未落地门禁（test-e2e/eval-offline/smoke-staging/backup-verify）如实保持退出非零，
   不纳入 ci 序列，避免「假绿」。
3. 诚实标记：GitHub Actions 首次运行结果待推送后确认；uv.lock 含清华镜像 URL（issue #12），
   runner 可达性待实测；AT13 完整操作（恢复演练、模型故障 trace）随 S5。
4. 踩坑记录：ruff 要求超集比较写法（app_tables >= EXPECTED_TABLES）；密钥扫描模式会命中
   裸 postgres://user:pass@ URL，工作流因此不硬编码数据库 URL（复用 compose 默认）。

## W05 阶段报告（2026-12-28）

**交付物**：策略领域（数据分级/风险 L0-L5/动作效果，纯函数评估、顺序冻结、默认拒绝），
动作摘要与操作键，审批与账本状态机，PolicyPort/ReceiptQuery 端口（冻结供 W04/W07），
approvals/operations 表与迁移 0004（部分唯一索引），ApprovalService（请求/决定/受批执行/
派发/确认/未知/对账），审批 HTTP 端点（列表/决定/账本），前端审批面板与 MSW handlers，
mock worker --with-approval 演示链路，契约快照与 schema.d.ts 更新，
验收记录 W05-AT05.md，ADR-0005。

**结论**：
1. AT05 全部操作与通过条件在真实 PostgreSQL 验证：双设备并发批准仅一次有效决定，篡改与
   到期均不得执行，结果未知进入 NEEDS_REVIEW 且对账后恢复无重复提交（下游计数恒为 1）；
   公网域名（ziya.naturedao.tech）完成审批链路真实联调（外发为 DemoSender 模拟，诚实标记）。
2. PolicyPort 冻结：W04 模型出站与 W07 工具调用必须产出 ActionProposal 并经策略评估，
   不得绕过策略直接外发。
3. 诚实标记：真实工具回执查询（W07）、真实租约校验（W03）、浏览器端审批体验（W12 完整）
   未验证，已在验收记录逐项标注。
4. 踩坑记录：decide 的任务触发名须与状态机一致（过去式 approved/rejected）；审批请求幂等
   比较需以原审批有效期重算摘要以隔离时间漂移；execute_approved 采用账本优先分派使恢复
   场景语义准确；gen-types.sh 仓库根路径错误（issue #19）。

**回归**：make ci 全绿（单元 217 / 集成 50 / web 13 项 / contract-check / 密钥扫描）；
证据：docs/acceptance/evidence/2026-12-28-W05-regression.log。

## W03 阶段报告（2026-12-28）

**交付物**：执行端口与适配器（队列租约 FOR UPDATE SKIP LOCKED、心跳、fencing 提交、heavy_slots
槽位表与服务、迁移 0005 runs.active 部分唯一索引），ExecutionService（领取/心跳/栅栏进度/
暂停取消收尾/回收分支），LangGraph 工作图（atlas/graphs/：状态/计划校验/限额与循环保护/
确定性假工具/运行时回调/检查点 schema 分离/版本注册表/确定性计划推导），
真实 Worker（apps/worker/worker.py：心跳循环、中断语义适配、暂停/审批/延迟收尾分派、
恢复消息服务端生成）与回收器（apps/worker/reclaimer.py），
故障注入脚本（scripts/fault_inject_w03.py，AT03 全场景真实子进程），
节点事件示例（docs/examples/w03-node-events.jsonl，22 条真实事件），
单元 28 项 + 集成 13 项，验收记录 W03-AT03.md，ADR-0006。

**结论**：
1. AT03 全部操作与通过条件在真实 PostgreSQL + 真实检查点验证：强停后 120 秒内重新取得
   （短租约等价 4.1s + 冻结配置断言 60+15<120）、旧提交被 fencing 拒绝、已完成动作不重做、
   重任务同时最多 1 个、暂停时不启动新工具；故障注入脚本真实子进程 18/18 通过。
2. 中断语义按 LangGraph 1.3.6 实测冻结（ADR-0006 第 5 条）：暂停/审批/延迟一律以 interrupt()
   表达，恢复消息由服务端生成；槽位延迟由图终局改为图中断（检查点保留位置、恢复不重做）。
3. 诚实标记：强停为进程内模拟（W13 复测）、真实工具与回执（W07）、真实隔离实例（W09）、
   真实 60 秒租约时序（W13）、浏览器端（W12）未验证，已在验收记录逐项标注。
4. 踩坑记录：Worker 独立进程必须显式注册默认图版本（issue #20，故障注入脚本首次运行暴露）；
   事务提前返回路径必须结束事务（issue #21）；LangGraph 检查点池连接串 URI 与关键字参数
   不可混用（否则池打开挂起）；循环保护计数口径须排除退避重试（ADR-0006 第 9 条）。

**回归**：make ci 全绿（单元 245 / 集成 63 / web 13 项 / contract-check / 密钥扫描）；
证据：docs/acceptance/evidence/2026-12-28-W03-regression.log。

## W04 阶段报告（2026-12-28）

**交付物**：模型网关领域层（atlas/domain/model_gateway.py：请求/结果契约、上下文预算纯函数、
数据边界硬过滤、三模式路由决策、用量映射、路由日志），端口层（atlas/ports/model_gateway.py：
ModelPort/ProviderAdapter/UsageSink/ProviderRegistry），适配器层（OpenAI 兼容协议适配器 +
HTTP 模拟器故障注入与出口监听 + 受信注册表 deploy/model-providers.json + JSONL 用量汇），
应用层路由网关（atlas/application/model_gateway.py：三模式路由、PolicyPort 出站评估、
上下文预算、指数退避与格式修正语义、工具提案双通道、流式），
能力探测脚本（scripts/probe_model_capabilities.py）与探测报告（docs/examples/w04-capability-probe-report.md），
路由日志样例（docs/examples/w04-routing-log.jsonl，5 条），
单元 47 项（领域 20 + 路由 21 + 契约 6）+ 集成 5 项（AT04）+ 真实契约/集成门控项，
验收记录 W04-AT04.md，ADR-0007。

**结论**：
1. AT04 全部操作与通过条件验证：私密请求商业及搜索出口为零（模拟器出口监听 + 路由日志
   egress_target 审计）；公开回退仅使用获准目标（TARGET_NOT_AUTHORIZED 硬拒绝）；
   429 指数退避且按次数停止；错误 JSON 修正最多一次后停止；缺价显示未知；
   真实 Spark 经完整网关链路完成可核查调用（4.3s，usage 可核查）。
2. 安全边界不降级：出站必经 PolicyPort（W05 冻结）；secret 入口拒绝；personal/confidential
   永不路由到云；云出站 L3 精确预授权按（模型×目标）绑定；allowed_targets 空集默认拒绝。
   策略表经 ADR-0007 扩展（POLICY_VERSION w05-1→w04-1，递增时无待审批，无实际失效影响）。
3. 推理模型特性落地（issue #4）：输出预算保留 30%（最低 256 token）覆盖思维链；
   max_tokens 不足（finish_reason=length）与格式错误区分处理，前者提示提高预算。
4. 诚实标记：商业云与搜索出口为 HTTP 模拟器（issue #7，无获准商业 API）；上下文上限与
   限流行为未压测（issue #3）；视觉未探测；网关挂接工作图与模型出站审批消费随后续工单。

**回归**：make ci 全绿（单元 292 / 集成 68 / web 13 项 / contract-check / 密钥扫描）；
证据：docs/acceptance/evidence/2026-12-28-W04-regression.log。

## W07 阶段报告（2026-12-28）

**交付物**：工具领域层与端口（atlas/domain/tools.py + atlas/ports/tools.py：描述符/调用契约/
受限上下文/结果六字段、注册与清单校验纯函数、版本固定语义、MCP 差异审核门），
工具 SDK（atlas/adapters/tools/：注册校验强制注册表、只读样例 echo/now/text_stats、
MCP 假服务与受信配置 deploy/mcp-services.json），工具网关（atlas/application/tools.py：
前置检查顺序冻结、零下游触达、超时取消、证据引用与用量），
技能适配器（atlas/adapters/skills/：FileSkillStore 摘要与 git show 旧正文、SkillValidator、
SqlSkillVersionRepository、SkillResolver 版本固定），迁移 0006（app.skills + app.skill_pins），
四示例技能（skills/daily-digest、research-notes、course-study、task-triage，全部只读），
技能校验 CLI（scripts/validate_skills.py）与版本清单（docs/examples/w07-skills-version-manifest.json），
单元 44 项 + 集成 7 项（AT07，真实 Git + 真实 PostgreSQL），验收记录 W07-AT07.md，ADR-0008。

**结论**：
1. AT07 全部操作与通过条件验证：同名工具/缺 schema 工具注册即拒；越权技能清单校验拒绝
   （L5 硬拒绝无例外、≥L3 须声明 escalation_reviewed），绕过清单直接调用亦被策略层
   APPROVAL_REQUIRED 拦截且 handler 零调用；执行中升级技能，旧任务经真实 git show 仍用
   v1 旧摘要与旧正文（v1 禁用后仍可解析），新任务仅加载已审核版本（未审核 v3 不加载）。
2. 安全边界不降级：注册校验强制（拒绝覆盖安装）；网关前置检查顺序冻结（任一失败零下游）；
   secret 入口拒绝；超时上限 600s；技能存储只读、无脚本执行路径；MCP 仅已配置服务 + 审核门。
3. 版本固定语义落地：任务启动固定已审核版本（app.skill_pins）；固定版本缺失/摘要不符/
   正文不可恢复一律诚实失败（SKILL_VERSION_MISSING/SkillContentDriftError），绝不静默升级。
4. 诚实标记：MCP 为进程内假服务（真实拾页接入待 W06 令牌，issue #5）；工具大结果 data_ref
   联动与 ToolGateway 图编排挂接（含 NEEDS_APPROVAL 审批消费）随后续工单（issue #22）。

**回归**：make ci 全绿（单元 336 / 集成 75 / web 13 项 / contract-check / 密钥扫描）；
证据：docs/acceptance/evidence/2026-12-28-W07-regression.log。

## W09 阶段报告（2026-12-28）

**交付物**：沙箱领域层与端口（atlas/domain/sandbox.py：SandboxQuota 限额冻结/BuildJobState
状态机/SandboxJobSpec/DisposalRecord/SandboxUnavailableError；atlas/ports/sandbox.py：
submit/status/cancel/collect/destroy_workspace/disposal_records 六端口），
Docker 执行器（atlas/adapters/sandbox/docker_executor.py：限额、--network=none 断网、
cap-drop=ALL、只读输入/状态卷、超时 kill 进程树、采集即销毁、工作区统一销毁、销毁记录），
诚实拒绝回退（unavailable.py），五夹具（fixtures/sandbox/：repair-demo 新增+筛选含预置测试、
timeout-demo、net-probe、path-probe、flaky-demo 两轮修复），构建服务
（atlas/application/build.py：准备/运行/测试/修复轮次/取消/成果三件套采集），
持久化（迁移 0007：app.build_runs + app.sandbox_disposals；SqlBuildRunRepository），
单元 22 项 + 集成 7 项（AT09，真实 Docker + 真实 PostgreSQL），验收记录 W09-AT09.md，ADR-0009。

**结论**：
1. AT09 全部操作与通过条件验证：维修 Demo 构建经预置测试验证新增与筛选（Ran 4 tests OK，
   成果三件套齐全）；超时程序进程树终止（TIMEOUT_KILL）且临时环境销毁；越权路径不可达
   （PATH_ISOLATED）；外部网络不可达（NETWORK_BLOCKED）；修复上限两轮，超限保留失败记录；
   flaky-demo 演示两轮内成功路径（状态卷跨轮次保留）。
2. 安全边界不降级：普通容器不构成充分隔离（§M09）——Docker 执行器仅用于已审核夹具，
   build 功能开关默认关闭，无合格节点诚实拒绝（SANDBOX_UNAVAILABLE），绝不降级执行；
   限额提交前再校验；作业终结（含取消/超时/不可用）finally 统一销毁工作区，无残留。
3. 修复过程发现并解决两问题：容器 --cap-drop=ALL 后 root 无 DAC_OVERRIDE 无法写宿主
   属主状态卷（状态目录置 0777，临时工作区随作业销毁）；unittest -v 输出走 stderr
   （测试报告合并两路输出）。
4. 诚实标记：截图交付以测试报告文本替代（容器无图形界面）；W09b 网页测试联调随 W08；
   build 子图挂接、模型驱动修复（E04）、依赖准备阶段未落地（issue #23）。

**回归**：make ci 全绿（单元 358 / 集成 82 / web 13 / 迁移 3 / contract-check / 密钥扫描）；
证据：docs/acceptance/evidence/2026-12-28-W09-regression.log。

## W06 阶段报告（2026-12-28）

**交付物**：知识领域层与端口（atlas/domain/knowledge.py：KnowledgeHit/引用解析/
normalize_rev/MemoryState 状态机/NoteDraft/InboxNoteReceipt/SearchOutcome.model_context
唯一出口；atlas/ports/knowledge.py：search/get_block/get_document/create_inbox_note +
MemoryRepositoryPort），拾页 MCP 真实适配器（atlas/adapters/knowledge/shiye_mcp.py：
streamable-http JSON-RPC、令牌文件路径读取、权限元数据保守映射），合成资料源与
合成资料集（fixture_source.py + fixtures/knowledge/ 允许/禁止/权限缺失三篇），
诚实拒绝回退（unavailable.py），知识服务（atlas/application/knowledge.py：检索管线
20 条/去重/首轮 6 段、回读裁决、笔记草稿确认幂等、记忆生命周期），
持久化（迁移 0008：app.memories；SqlMemoryRepository 写后提交），
API（apps/api/routers/knowledge.py：/knowledge/search、/sources/{id}、/memories CRUD、
笔记草稿/确认；CSRF/幂等/If-Match 纪律），联调探针（scripts/kb_write_probe.py），
单元 22 项 + 集成 10 项（AT06，真实 PostgreSQL + 真实拾页写入联调），
验收记录 W06-AT06.md，ADR-0010。

**结论**：
1. AT06 全部操作与通过条件验证：允许/禁止材料同关键词查询——受限段落未进入任何
   模型（model_context 唯一出口守卫），允许引用可定位（get_block 回读一致），
   修改版本回读提示「v1 → v2」并重新获取；批准保存测试摘要只创建一条
   inbox=true、rag=false 笔记（服务层幂等 + 真实拾页写入联调 verify_count=1、
   清理 deleted）；撤销记忆后重新查询不再召回。
2. 拾页写路径首次真实验证（issue #5 处置）：令牌只以文件路径出现；tags 字符串类型
   实测修正；kb:ask/kb_add_url 仍不启用（费用与外发需用户批准）。
3. 安全边界不降级：知识源未配置 → KB_SOURCE_UNAVAILABLE 诚实拒绝，绝不以合成资料
   冒充真实数据；权限元数据缺失 → processing_allowed 保守 False；API 全栈纪律
   （401/403/404/409/幂等）经 TestClient 验证。
4. 过程修复：事务纪律（仓储写后提交 + 测试会话 with 关闭，杜绝 idle-in-transaction
   持锁，issue #21 同款教训）；草稿存储改 app.state 共享（单进程部署，多 worker
   限制如实标记 ADR-0010 第 4 条）。

**回归**：make ci 全绿（单元 380 / 集成 92 / web 13 / 迁移 3 / contract-check / 密钥扫描）；
证据：docs/acceptance/evidence/2026-12-28-W06-regression.log。

## W11 阶段报告（2026-12-28）

**交付物**：调度领域契约（atlas/domain/scheduling.py：cron/IANA 时区校验、
next_occurrences/missed_occurrences DST 纪律、fire_key、24h 补跑窗口、晨报模板）、
调度端口与仓储（计划/触发/通知/Outbox，FOR UPDATE SKIP LOCKED + 唯一约束）、
应用服务（ScheduleService CRUD/SchedulerService tick/上传事件/消息同步/通知重试/
NotificationService）、调度入口 apps/scheduler/worker.py（15 秒循环 + --once）、
迁移 0009（app.schedules/triggers/notifications/outbox）、API 路由
（/api/v1/schedules 与 /api/v1/notifications）、单元 15 项 + 集成 13 项新增（AT11）、
ADR-0011、验收记录 docs/acceptance/W11-AT11.md、契约快照 + 前端类型再生成。

**结论**：
1. AT11 全场景通过：上海 07:00 恰好一任务一触发、双调度器竞争（行锁 + fire_key
   唯一约束兜底）、停机两天记跳过不建任务、窗口内只补最近一次、重复上传事件
   去重、暂停不新增、渠道故障独立退避重试且业务任务数为 0、DST 缺口/回拨补测。
2. 事务口径（ADR-0011 第 2 条）：触发 + 任务同提交（复用 TaskService 提交纪律），
   next_at 推进独立提交；崩溃恢复由 fire_key 唯一约束闭合「每个触发键恰好一个任务」。
3. 通知与业务彻底解耦：任务生命周期 → 站内消息（event_id 幂等）；外部推送可选，
   未配置诚实标记不可达 + 指数退避，绝不重跑业务、绝不模拟冒充。
4. 诚实标记：worker 常驻部署单元待运维阶段；上传事件与 W10 uploads 挂钩待后续
   工单；渠道机制经测试替身验证（issue #25）。
5. 踩坑记录：SQLAlchemy text() 中 :param::jsonb 双冒号解析冲突（改 CAST）；
   测试欠账时刻计算须以 UTC 差核对（30h ≠ 6h，窗口判定差之毫厘）。

**回归**：make ci 全绿（单元 395 / 集成 105 / web 13 / 迁移 3 / contract-check / 密钥扫描）；
证据：docs/acceptance/evidence/2026-12-28-W11-regression.log。

## W08 阶段报告（2026-12-28）

**交付物**：atlas/domain/research.py（出口守卫/URL 规范化/注入检测/结构化抽取/
报告校验）、atlas/ports/research.py（SearchPort/FetchPort/BrowserPort/ResolverPort）、
atlas/adapters/research/（系统解析、录制搜索模拟、真实 HTTP 抓取 + 模拟抓取、
浏览器页面模型模拟）、atlas/application/research.py（ResearchService 五阶段管线）、
atlas/graphs/research.py（LangGraph w08-research 子图）、fixtures/research/（AT08
夹具）、docs/examples/w08-research-report-sample.json（报告样例）、ADR-0012、
验收记录 docs/acceptance/W08-AT08.md。

**结论**：
1. AT08 全场景通过：动态列表页点击/翻页/截图（上限 5 页保护）、重复链接摘要
   去重、提示注入 QUARANTINED 隔离（内容仅作数据）、内网重定向请求前拦截
   （169.254.169.254 云元数据，绝不发请求）、冲突日期并列不裁决、全部来源
   失败 RESEARCH_ALL_SOURCES_FAILED 不生成成功结论。
2. 出口守卫三层（名称 → 解析 → IP）在真实 HTTP 路径与模拟路径双层验证；
   link_local 判定先于 private（169.254.0.0/16 双属性，理由口径精确化）。
3. 子图状态仅 JSON 可序列化视图（检查点纪律），重载荷留节点执行上下文；
   失败路径条件边（no_results/all_sources_failed/validation_failed）。
4. 诚实标记：真实 Playwright 未验证（#26）、搜索 API 未授权录制先行（#7）、
   子图 Worker 挂接待落地（#27）、引用语义支持固定缺口人工抽检。
5. 踩坑记录：以模板字面量写入正则会吞反斜杠（空白类退化为字面量 s、转义引号
   退化为裸引号），修复后须以 repr/字符码逐一核验；ipaddress 对 169.254.0.0/16
   同时标记 private 与 link_local，守卫判定顺序决定理由口径。

**回归**：make ci 全绿（单元 431 / 集成 112 / web 13 / 迁移 3 / contract-check / 密钥扫描）；
证据：docs/acceptance/evidence/2026-12-28-W08-regression.log。

## W12 完整阶段报告（2026-12-28）

**交付物**：页面全集（首页/对话/知识/计划/设置 + 任务/详情/登录升级）、
诚实占位页（学习/技能/模型）、PWA 离线壳（manifest/sw.js/icons）、
事件流缺口恢复（EventBuffer + after 重连）、安全 Markdown 渲染、状态三重
表达徽章、离线纪律（横幅 + 批准禁用）、版本冲突横幅、登出清缓存、
移动优先样式（≤480px 单列、≥44px 触控、focus-visible）、CSS Modules；
MSW 夹具扩展；web 测试 13 → 47 项；ADR-0013；验收记录 W12-AT12-full.md。

**结论**：
1. AT12 代码级验收通过：缺口补史、409 冲突、离线拦截、Markdown 安全、
   各页面交互均有测试守卫；make ci 全绿（web 47 项）。
2. 诚实标记：对话式多轮后端未接入（提交标准任务）；学习/技能/模型占位
   （W14/W13 接入）；录屏与真机 E2E 未做（#28）；SW 策略未经真实浏览器验证。
3. 任务列表状态文案改为中文标签（QUEUED → 排队中），配套更新既有测试断言，
   属三重表达要求的预期变更。

**回归**：make ci 全绿；证据 docs/acceptance/evidence/2026-12-28-W12-regression.log。

## W14 阶段报告（2026-12-28）

**交付物**：学习领域模型（章节/作答历史/换版差异）、材料解析（md/ipynb，
nbformat 只读、outputs 忽略、零执行）、LearningService（导入/判题/进度/换版
映射）、迁移 0010（app.lessons）、lessons REST 路由（CSRF + 幂等）、
w14-learn 子图注册、四件教材夹具（含恶意活动输出）、OpenAPI 快照与前端
类型再生成、LearnPage 真实接入（替换 W12 占位）；单元 13 项 + 集成 3 项 +
web 3 项；ADR-0014；验收记录 W14-AT14.md。

**结论**：
1. AT14 全场景代码级验收通过：两节 Notebook 导入、答错重试（反馈附参考
   答案）、重启后续学位置准确、跨设备一致、换版差异确认不静默错位、
   恶意输出零泄漏、代码执行零次。
2. 诚实标记：主图 kind=learn 分派与 Worker 消费待图编排批次（#29，与
   #22/#23/#24/#27 同批）；重启 Worker 以全新服务实例模拟；E03 待 W15。

**回归**：make ci 全绿；证据 docs/acceptance/evidence/2026-12-28-W14-regression.log。

## W13 阶段报告（2026-12-28）

**交付物**：备份脚本（pg_dump -Fc + 清单哈希/行数）、恢复演练脚本（空库
恢复 + 核验 + 撤销旧会话 + 零外发）、AT13 集成测试（真实容器演练）、
指标查询脚本 + 样例、压测脚本 + 本地基线（p95 9.9ms 零错误）、模型回归
门控说明、运行手册 docs/runbook.md、systemd 部署单元模板 ×4、ADR-0015、
验收记录 W13-AT13.md。

**结论**：
1. AT13 通过条件代码级验证：备份年龄 ≤ 24h、哈希一致、旧会话无效、
   恢复环境零真实外发（结构性）、RTO 远低于 4h；trace 定位路径固化。
2. 诚实标记：systemd 单元未真实主机演练；Q02 全口径需目标云电脑；
   模型契约回归真实运行需用户授权；OTel 面板未引入。

**回归**：make ci 全绿（单元 444、迁移 3、集成 116、web 49）；证据
 docs/acceptance/evidence/2026-12-28-W13-regression.log。

## W15 阶段报告（2026-12-28）

**交付物**：发布验收汇总 docs/acceptance/W15-release.md（AT01–AT14 汇总、
E01–E06 旅程状态、Q 门禁状态、发布/回滚步骤、交付清单、用户授权事项）、
版本标签 v0.1.0-preview（开发预览）。

**结论**：
1. P0/P1 清零，阻断条件未触发；按 §8.2 交付开发预览。生产切换与
   E01–E06 真实走查须用户独立授权（§8.3）。
2. E04 原型旅程未验证（build 子图图编排挂接待落地 #23），如实记录。
3. 全部诚实标记汇总于 issues.md（#1–#30）与 W15-release.md §6。

**回归**：W15 无代码变更（纯文档/标签）；最近回归证据
 docs/acceptance/evidence/2026-12-28-W13-regression.log（make ci 全绿）。

## W16 阶段报告（2026-12-28）

**需求来源**：用户看到「模型」诚实占位页后提出「要有一个完整的模型配置的
功能，方便接入各种模型，对应不同的用途」。开工单 W16（M04 扩展）。

**交付物**：领域校验（atlas/domain/model_config.py）、存储（迁移 0011：
app.model_providers / app.model_routes）+ 端口与仓储（atlas/ports/model_config.py、
atlas/adapters/model_config/repository.py）、应用服务（bootstrap 种子引导 /
CRUD / 路由校验 / 路由日志 / provider_specs）、API（apps/api/routers/models.py，
契约快照与前端类型已再生成）、前端 ModelsPage 真实页面（替换 W12 占位：
供应商列表/新增编辑/启停/删除二次确认 + 用途路由编辑器 + 生效视图 + 路由
日志 + 诚实说明）+ MSW 有状态夹具，单元 14 项 + 集成 14 项 + web 6 项，
验收记录 W16-AT16.md，ADR-0016。

**结论**：
1. 供应商接入不再改文件重启：表空时受信 JSON 引导导入（spark/commercial-sim），
   此后 DB 为准；创建幂等（Idempotency-Key）、删除被引用供应商 409 阻断。
2. 安全零降级：密钥只存/只显文件路径，API 与页面绝不读取内容；路由是偏好，
   隐私出口边界（W04 冻结口径）不可绕过；CSRF/同源/鉴权全口径复测通过。
3. 诚实标记：worker 按用途路由运行时消费待图编排批次（issues.md #31，与
   #22/#23/#24/#27/#29 同批）；契约测试仍走 CLI 门控（ATLAS_SPARK_CONTRACT=1）。

**回归**：make ci 全绿（单元 458 / 迁移 3 / 集成 130 / web 54 / contract-check /
密钥扫描）；证据 docs/acceptance/evidence/2026-12-28-W16-regression.log。

## W17 阶段报告（2026-12-28）

**需求来源**：用户反馈「为什么我提交一个对话也要排队」。诊断确认两层原因：
Worker 常驻进程未运行；且 W02 预建的 w02-mock 占位运行行使真实 Worker 领取后
版本未注册而失败——API 创建的任务从未被真实执行过。用户答复「开工吧」。

**交付物**：对话图 atlas/graphs/chat.py（w17-chat，经 ModelGateway 真实调用，
隐私映射从严），claim_next 按 kind 分派图版本 + w02-mock 占位运行受控落定，
Worker 网关装配（W16 DB 为准 + JSON 兜底 + 用量汇入路由日志；测试注入口），
dev-services Worker 常驻，前端任务详情渲染回答 + SSE 订阅补 step 类型（真实
缺陷修复），单元 6 项 + 集成 4 项 + web 用例更新，验收记录 W17-AT17.md，ADR-0017。

**结论**：
1. 对话提交后由 Worker 真实执行并回答（不再永远排队）；API 创建的任务首次
   真正走通真实 Worker 链路；回答经 step 事件 SSE 实时呈现。
2. 安全纪律不降级：出站必经 W04 网关（隐私过滤 + 策略评估 + 路由日志）；
   网关异常细节不入事件；密钥只经文件路径。
3. 诚实标记：单轮问答（多轮/流式待 #32）；research/build/learn 分派仍走
   w03-1 假工具主图（图编排后续批次）；集成验证以契约替身注入网关，真实
   Spark 经部署冒烟单独记录。

**回归**：单元 464（+6）/ 迁移 3 / 集成 134（+4）/ web 55（+1）/ mypy / ruff 全绿；
证据 docs/acceptance/evidence/2026-12-28-W17-regression.log。

## W18 阶段报告（2026-12-29）

**需求来源**：W17 交付后按开发计划推进图编排第二批（调研分派）；用户指示
「开工」按建议顺序执行。

**交付物**：claim_next kind 分派增 research → w08-research；Worker 子图构建
分支（服务注入式 build_research_graph + 检查点接线）；搜索源诚实策略
（UnavailableSearchSource + research_recordings_path 配置）；search 节点
ResearchError 处理与 route_after_search 错误覆盖修复（真实缺陷）；报告摘要
_research_summary 经 step 事件回写；crash 分支 traceback 日志；单元 5 项 +
集成 3 项，验收记录 W18-AT18.md，ADR-0018。

**结论**：
1. 调研任务提交后由 Worker 经 w08-research 子图真实执行；报告摘要（事实/
   依据链接/冲突并列/缺口/诚实标记）经任务详情 step 事件呈现。
2. 安全纪律不降级：搜索未授权诚实失败 SEARCH_UNAVAILABLE，绝不以模型常识
   冒充搜索结果；抓取走真实 HTTP 管线（DNS 出口守卫拦截回环/内网/元数据）。
3. 诚实标记：真实搜索 API 待 #7 授权（录制夹具模拟先行）；真实浏览器待
   #26；learn/build/knowledge 分派未接（#29/#23/#24）。

**回归**：单元 469（+5）/ 集成 137（+3）/ web 55 / tsc / vite build /
contract-check / ruff / mypy 全绿；make ci 全序列通过；证据
docs/acceptance/evidence/2026-12-29-W18-regression.log。

## W19 阶段报告（2026-12-29）

**需求来源**：issue #32（多轮记忆与流式输出）；W18 交付后用户指示「继续」。

**交付物**：w19-chat 多轮对话图（history 状态 + stream 优先/诚实回退），
Worker 会话线程（thread_id=对话根 id，epoch 区分新一轮与同轮恢复），
conversation_id → parent_id 映射与校验（PARENT_NOT_FOUND/PARENT_INVALID，
安全补强），GET /tasks/{id}/conversation 会话查询端点，ChatPage 会话页升级
（会话区/跟进/SSE 增量）+ TaskDetailPage delta 渲染，单元 5 项 + 集成 4 项 +
web 3 项，验收记录 W19-AT19.md，ADR-0019。

**结论**：
1. 对话跟进真实携带记忆：第二轮模型请求 recent 段含第一轮完整问答
   （历史经检查点持久化，不新建表、不落盘原文）。
2. 流式输出：delta 经 step 事件增量推送，对话页/任务详情实时呈现；网关无
   流式能力时诚实回退 generate。
3. 安全纪律不降级：conversation_id 校验（存在/同属主/chat）；异常细节不入
   事件；隐私映射从严不变；w17-chat 旧运行兼容（AT17 回归全过）。
4. 诚实标记：会话列表/逐 token 渲染未落地（#34）；真实 Spark 流式经部署
   冒烟单独记录（费用门控）。

**回归**：单元 474（+5）/ 集成 141（+4）/ web 58（+3）/ tsc / vite build /
contract-check / ruff / mypy 全绿；make ci 全序列通过；证据
docs/acceptance/evidence/2026-12-29-W19-regression.log。

## W20 阶段报告（2026-12-29）

**需求来源**：《Ziya-开发完成情况审查与修复交接-2026-12-29》修复清单；用户指示
「阅读文档完善和修复系统问题」。

**交付物**：A01 核查约束（显式结论 succeeded/not_executed + 有效证据，占位文本
422 拒绝且不改状态；UNKNOWN 账本同步 CONFIRMED/NOT_SENT；审计 task.reconcile；
证据只存 SHA-256 受控摘要）；A02 回复输入（契约新增 input_ref，Atlas-02 §6；
tasks.pending_input 暂存；Worker 恢复分支消费一次后清空；前端移除强制转换）；
A03 模拟门禁（生产路径默认禁用 fake.* 兜底，能力缺失诚实失败 CAPABILITY_UNAVAILABLE；
测试模式 --allow-simulated 显式开启并标识 simulated=True）；A06 dev-services.sh
纳入 Scheduler 启停/状态；A09 迁移 0012（operations.approval_id 唯一索引 +
存量冲突检查）。新增 AT20 集成 10 项；状态机与 AT05 用例适配新契约。

**结论**：
1. 命令路径全部受契约约束：缺结论/占位证据/空回复 → 422 不改状态；重放与
   过期版本 → 409；核查结论同步操作账本并留审计痕迹。
2. 模拟结果不再与真实交付混淆：生产路径能力缺失诚实失败；测试模式清晰标识。
3. 开发部署与代码一致：atlas 库迁移至 0012，API/Worker/Scheduler 经
   dev-services.sh 重启（Scheduler 15s 扫描正常），livez/readyz 与 OpenAPI 契约
   冒烟通过（运行实例 CommandRequest 含 input_ref）。
4. 诚实标记：WAITING_INPUT 端到端暂不可达（learn 图未被 Worker 分派，#29）；
   A09 角色分离未核验、表命名差异仅记录；A04/A05/A07/A08/A10/A11 未实施
   （待授权/后续工单，#35）。

**回归**：单元 474（1 跳过）/ 集成 151（+10，1 跳过）/ web 58 / tsc /
vite build / contract-check / ruff / mypy 全绿；开发环境重启冒烟通过。

## W20 第二轮阶段报告（2026-12-30）

**需求来源**：《Ziya-第二轮复查与修复交接-W20-2026-12-30》；用户指示
「阅读文档完善和修复系统问题」（继续）。

**交付物**：B01 逐笔核查（核查命令按 op_key 绑定目标操作：未指定 422、目标
不可见 404、非待核查状态 409，均不修改账本；只同步目标笔结论，其余保持
UNKNOWN、任务保持冻结；末笔后按全部操作结果定 QUEUED（有已确认成功）或
CANCELLED；审计 payload 关联 operation_id/op_key/operation_state/
remaining_unknown；前端逐笔列出 UNKNOWN 操作并支持选择目标笔）；B02 续答
真实消费（learn 图接入 Worker 分派，版本升级 w14-learn；修复 present→
wait_answer 静态边致 completed 路径也被中断的缺陷；material_refs 迁移 0013
持久化；等待中断发 learn-answer-requested 步骤事件并释放租约；终态发
learn-report 并清 pending_input；旧图版本明确拒绝 GRAPH_VERSION_UNSUPPORTED）；
B04 角色分离（deploy/roles-b04.sql：atlas_app 业务 DML 完整、app.audit 只增
不改删；atlas_migrator 接管表 OWNER 与 schema 权限；幂等脚本，口令为开发
预览占位）。新增集成 12 项（B01 4 + B02 6 + B04 2）与 web 3 项。

**结论**：
1. 核查不再误确认：双 UNKNOWN 场景核查首笔后第二笔仍 UNKNOWN、任务保持
   NEEDS_REVIEW；末笔按全部结果决定恢复或终止；并发核查由乐观版本 409 拒绝。
2. 续答真实消费：learn 任务经 Worker 自然进入 WAITING_INPUT 并释放租约，回复
   被学习图实际消费（attempts 落库 correct=True）；重复/空输入拒绝；领取后
   崩溃回收恰好消费一次；终态前崩溃重启干净收尾。
3. 审计防改有脚本与测试路径：应用角色不能改删 app.audit；迁移角色可独立升级
   空库；当前运行库仍以 atlas 身份连接，生产角色切换待授权。
4. 诚实标记：A04/A05/A07/A08/A10/A11 未实施（待授权/后续工单）；B03 模拟门禁
   保护保留；B02 多章教材需多轮回复逐章消费。

**回归**：单元 474（1 跳过）/ 集成 163（+12，1 跳过）/ web 61 / tsc /
vite build / contract-check / ruff / mypy 全绿；运行库已迁移 0013，服务重启
冒烟通过。

## 更新日志

- 2026-12-31 搜索查询 LLM 改写交付（最佳实践落地）：新增 atlas/graphs/query_rewrite.py
  （口语查询关键词化改写 + 严格 JSON 校验防 semantic drift + 失败降级原始查询兜底）；
  w20-chat 搜索节点升级「改写 → 多查询检索 → 按 URL 去重合并 → 抓取前 3 条正文」，
  附 chat-search 步骤事件可观测实际查询；调研图新增 query_rewriter 注入点
  （ATLAS_RESEARCH_QUERY_REWRITE 开关，默认关、部署脚本开启）；单元 +24 / 集成 +2
  （单元 498 / 集成 170 / web 68 全绿）；真实冒烟：口语查询改写为 3 条关键词查询，
  检索结果从字典站垃圾改善为央视网/澎湃/头条等真实新闻信源
- 2026-12-31 对话联网搜索交付：w20-chat 对话图（search → answer，同意门禁搜索节点）；
  对话页勾选「允许本次对话联网搜索」→ web.public.read scope → task.created 记录
  public_search → Worker 校验后注入搜索源（查询 = 最新消息原文，抓取前 3 条正文）；
  搜索/抓取失败诚实说明不阻断回答；单元 +3 / 集成 +2 / web +2（单元 477 / 集成 168 /
  web 68 全绿）；真实冒烟通过——同意链路端到端生效，搜索质量缺口如实呈报
- 2026-12-31 联网搜索服务接入：Agent Search 真实搜索（同意门禁 + HTTP 适配器 + 前端授权勾选 + 调研抓取 SSRF 加固）；真实冒烟通过（单元 474+1 跳过 / 集成 166+2 跳过 / web 61 / tsc / build / contract / ruff / mypy 全绿）；issue #7 部分处置
- 2026-12-30 W20 第二轮复查修复交付：B01 逐笔核查 op_key 绑定 / B02 learn 续答真实消费（w14-learn + 迁移 0013）/ B04 角色分离脚本（提交 cbe14f5/016f301/5563960/ba5a565；集成 163+1 跳过；issue #36）
- 2026-12-29 W20 开发审查第一批修复交付：A01 核查约束 / A02 回复输入 / A03 模拟门禁 / A06 调度进程 / A09 唯一索引（提交 cd7b82f；AT20 集成 10 项；issue #35）
- 2026-12-29 W19 多轮对话交付：w19-chat 对话图（检查点记忆 + 流式 delta）+ conversation_id 会话 API + 对话页升级（ADR-0019；AT19 验收通过）
- 2026-12-29 W18 调研子图分派交付：research → w08-research + 搜索诚实失败策略 + 报告摘要 step 回写（ADR-0018；AT18 验收通过）
- 2026-12-28 W17 对话真实执行与 Worker 常驻交付：w17-chat 对话图 + kind 分派 + SSE step 修复（ADR-0017；AT17 验收通过；部署冒烟另行记录）
- 2026-12-28 W16 模型配置功能交付：供应商管理 + 用途路由 + 路由日志 + ModelsPage 真实接入（ADR-0016；AT16 验收通过）
- 2026-12-28：W15 发布验收包交付（发布汇总 + v0.1.0-preview 开发预览标签）；
  W00–W15 全部工单处置完毕；生产切换与用户验收待授权。
- 2026-12-28：W13 运维与评测完成（M13，AT13 通过：备份恢复演练真实容器
  验证、哈希一致、旧会话无效、压测基线入库），feat/W13-ops 合并回 main；
  ADR-0015 冻结；只剩 W15 发布验收。
- 2026-12-28：W14 学习助手完成（M14，AT14 代码级验收通过：导入零执行、
  答错重试、续学准确、换版确认），feat/W14-learning 合并回 main；ADR-0014
  冻结；S4 收官，下一步 W13 汇总。
- 2026-12-28：W12 完整交互客户端完成（M12，AT12 代码级验收通过：缺口补史、
  版本冲突、离线纪律、Markdown 安全、页面全集 + PWA 离线壳），feat/W12-full
  合并回 main；ADR-0013 冻结；web 测试 13 → 47；下一步 W14 学习助手。
- 2026-12-28：W08 调研与浏览器完成（M08，AT08 代码级验收通过：动态页点击/
  翻页/截图、重复链接去重、注入隔离、内网重定向拦截、冲突并列、全败不结论），
  feat/W08-research 合并回 main；ADR-0012 冻结（出口守卫三层、重定向纪律、
  浏览器接口优先、证据/报告纪律、抽取口径、搜索模拟、子图编排）；S3 收官，
  下一步 W12 完整。
- 2026-12-28：W11 调度与通知完成（M11，AT11 代码级验收通过：双调度器竞争、停机
  补跑、重复上传、渠道故障、DST 补测全场景真实 PostgreSQL 验证 + worker 进程冒烟），
  feat/W11-scheduling 合并回 main；ADR-0011 冻结（触发唯一性、事务口径、补跑语义、
  DST 纪律、通知解耦、上传事件来源）；S3 余 W08 调研/浏览器。
- 2026-12-28：W06 知识与记忆完成（M06，AT06 代码级验收通过，拾页写路径真实联调
  首次验证——恰好一条可丢弃笔记创建/回读/清理），feat/W06-knowledge 合并回 main；
  ADR-0010 冻结（模型上下文唯一出口、检索管线、版本号裸格式、笔记幂等、记忆
  状态机、事务纪律）；下一步 W11 调度。
- 2026-12-28：W09 开发与沙箱完成（M09，AT09 代码级验收通过，五夹具真实 Docker 验证），
  feat/W09-sandbox 合并回 main；ADR-0009 冻结（夹具级隔离、诚实拒绝、限额、工作区模型、
  状态机与销毁纪律）；S3 开局，下一步 W06 知识。
- 2026-12-28：W07 工具与技能完成（M07，AT07 代码级验收通过，真实 Git 版本固定场景验证），
  feat/W07-tools-skills 合并回 main；ADR-0008 冻结（注册校验强制、前置检查顺序、版本固定、
  MCP 审核门、无脚本执行、技术栈映射）；S2 完成，下一步 W06 知识 / W09 隔离接口先行。
- 2026-12-28：W04 模型网关完成（M04，AT04 代码级验收通过，真实 Spark 四项能力探测通过、
  经网关链路可核查调用），feat/W04-model-gateway 合并回 main；ADR-0007 冻结（策略表扩展经
  ADR 程序、出站必经 PolicyPort、三模式与预算口径）；下一步 W07 工具技能。
- 2026-12-28：W03 持久化执行完成（M03，AT03 代码级验收通过，故障注入脚本真实子进程 18/18），
  feat/W03-persistent-execution 合并回 main；ADR-0006 冻结（租约 fencing/中断语义/槽位租约）；
  issue #20（Worker 图注册缺失）与 #21（事务纪律泄漏）已修复；下一步 W04 模型网关 / W07 工具技能。
- 2026-12-28：W05 策略与审批完成（M05，AT05 代码级验收通过，公网审批链路真实联调），
  feat/W05-policy-approval 合并回 main；S2 开局，PolicyPort 冻结，下一步 W03 持久化执行。
- 2026-12-28：GitHub Actions 首次运行失败（npm ci ERESOLVE：openapi-typescript 对等依赖与 TS7 冲突），
  移除 apps/web 冗余依赖修复（fix/W13-ci-npm-peer）；第二次运行全步骤通过，CI 流水线首次全绿。
  uv.lock 清华镜像在 runner 侧可达（issue #12 疑虑排除）。
- 2026-12-28：W13 CI 起步完成（make ci 重排 + 空库迁移测试 3 项 + GitHub Actions ci.yml），
  feat/W13-ci-start 合并回 main；S1 阶段收官，下一步 S2/W05 策略与审批。

- 2026-12-28：W12 骨架完成（M12 交互客户端骨架，AT12 骨架子集验收通过），feat/W12-web-skeleton 合并回 main；
  前端由同一 uvicorn 在 https://ziya.naturedao.tech/ 提供（同源会话/CSRF），登录后即可操作任务/项目/成果。

- 2026-12-28：部署公网测试入口 https://ziya.naturedao.tech（nginx TLS + frp 隧道 → 本机 127.0.0.1:8090 uvicorn；
  deploy/dev-services.sh 管理服务进程）。真实 HTTP 验证：登录/上传/下载/导出/SSE 全通过；issue #17 部分处置。
- 2026-12-28：W10 完成（M10 项目与成果，AT10 代码级验收通过），feat/W10-artifacts 合并回 main；
  代码已推送远端仓库 github.com/gaoyanagent-ctrl/ziya_agent。
- 2026-12-27：代码基线推送至远端仓库 git@github.com:gaoyanagent-ctrl/ziya_agent.git（main 及 feat/W01-auth、feat/W02-tasks 分支）；推送前密钥扫描通过，无真实凭据入库。
- 2026-12-27：W02 完成（M02 任务与事件，AT02 代码级验收通过），feat/W02-tasks 合并回 main。
- 2026-12-27：W01 完成（M01 身份与设备，AT01 代码级验收通过），feat/W01-auth 合并回 main。
- 2026-12-27：W00 完成，仓库初始化，设计基线入库，开发顺序确定（见 development-order.md）。

- 2026-12-27：W01 完成（M01 身份与设备，AT01 代码级验收通过），feat/W01-auth 合并回 main。
- 2026-12-27：W00 完成，仓库初始化，设计基线入库，开发顺序确定（见 development-order.md）。

- 2026-12-27：W00 完成，仓库初始化，设计基线入库，开发顺序确定（见 development-order.md）。
