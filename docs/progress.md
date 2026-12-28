# 项目进度

**项目** Atlas（ziya）个人 AI Agent ・ **基线** Atlas-01/02/03 v1.0（2026-12-27）
**当前阶段** S1 进行中 → W01、W02 已完成（2026-12-27），下一步 W10 项目与成果。

## 阶段状态

| 阶段 | 内容 | 状态 |
|---|---|---|
| S0 可行性 | W00 环境核查与基线 | ✅ 完成（2026-12-27） |
| S1 可运行骨架 | W01 身份、W02 任务事件、W10 成果、W12 骨架、W13 CI | ⏳ 进行中（W01 ✅、W02 ✅ 2026-12-27） |
| S2 受控执行 | W03 持久化、W04 模型网关、W05 策略审批、W07 工具技能 | 未开始 |
| S3 四类执行能力 | W06 知识、W08 调研、W09 沙箱、W11 调度 | 未开始 |
| S4 用户工作流 | W12 完整、W14 学习助手 | 未开始 |
| S5 交付 | W13 汇总、W15 发布验收 | 未开始 |

## 工单状态

| 工单 | 模块 | 依赖 | 状态 | 备注 |
|---|---|---|---|---|
| W00 | 环境核查 | — | ✅ 完成 | 产出 environment/integration-matrix/ADR-0001/.env.example/夹具清单 |
| W01 | 身份与设备 | W00 | ✅ 完成 | 验收记录 docs/acceptance/W01-AT01.md；提交 a43e392 |
| W02 | 任务与事件 | W01 | ✅ 完成 | 验收记录 docs/acceptance/W02-AT02.md；提交 5eff80a；契约快照 docs/contracts/openapi.json |
| W10 | 项目与成果 | W01 | 待开始 | 与 W02 可并行 |
| W12 | 交互客户端 | W02 契约 | 待开始 | S1 先做骨架 + MSW |
| W13 | 运维与评测 | W01 起步 | 待开始 | CI 本地序列已建立并含 contract-check（W02 落地）；W13 全量未开始 |
| W05 | 策略与审批 | W02 | 待开始 | 先冻结策略端口（W04/W07 前置） |
| W03 | 持久化执行 | W02 | 待开始 | |
| W04 | 模型网关 | W01、W05 端口 | 待开始 | Spark 已探测通过，见 environment.md |
| W07 | 工具与技能 | W05、W10 | 待开始 | |
| W11 | 调度与通知 | W02、W05 | 待开始 | |
| W06 | 知识与记忆 | W04、W05、W10 | 待开始 | 拾页写路径未验证，需专用令牌 |
| W09 | 开发与沙箱 | W03、W07、W10 | 待开始 | 隔离节点缺失，接口先行 |
| W08 | 调研与浏览器 | W03、W04、W07、W09 | 待开始 | 搜索 API 未授权，模拟先行 |
| W14 | 学习助手 | W03、W06、W09 | 待开始 | |
| W15 | 发布与验收 | W01–W14 | 待开始 | |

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

## 更新日志

- 2026-12-27：代码基线推送至远端仓库 git@github.com:gaoyanagent-ctrl/ziya_agent.git（main 及 feat/W01-auth、feat/W02-tasks 分支）；推送前密钥扫描通过，无真实凭据入库。
- 2026-12-27：W02 完成（M02 任务与事件，AT02 代码级验收通过），feat/W02-tasks 合并回 main。
- 2026-12-27：W01 完成（M01 身份与设备，AT01 代码级验收通过），feat/W01-auth 合并回 main。
- 2026-12-27：W00 完成，仓库初始化，设计基线入库，开发顺序确定（见 development-order.md）。

- 2026-12-27：W01 完成（M01 身份与设备，AT01 代码级验收通过），feat/W01-auth 合并回 main。
- 2026-12-27：W00 完成，仓库初始化，设计基线入库，开发顺序确定（见 development-order.md）。

- 2026-12-27：W00 完成，仓库初始化，设计基线入库，开发顺序确定（见 development-order.md）。
