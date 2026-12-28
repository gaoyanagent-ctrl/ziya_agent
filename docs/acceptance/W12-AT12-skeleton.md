# W12 验收记录 · AT12 交互客户端骨架（骨架阶段）

- **工单 / 模块 / 验收**：W12 / M12 交互客户端（骨架阶段）/ AT12（骨架子集）
- **版本 / 提交**：feat/W12-web-skeleton 分支（2026-12-28），合并提交见 git 历史
- **环境**：gyoldserver 共享开发机；Node v22.22.1 / npm 9.2.0；React 19.3.1、react-router 8.5.5、
  @tanstack/react-query 5.109、TypeScript 7.1.2、Vite 8.4.6、vitest 5.1.2、jsdom 31、MSW 3.0.13、
  Testing Library（react 16.3 / jest-dom 8 / user-event 14.6）；后端 uvicorn 127.0.0.1:8090（真实 PostgreSQL）；
  公网入口 https://ziya.naturedao.tech（nginx TLS + frp）
- **AT12 骨架操作**（Atlas-03 骨架子集）：登录页、任务列表/创建/详情、项目列表/详情、
  成果清单/上传/下载入口、SSE 事件流渲染；组件测试以 MSW 模拟后端。
- **通过条件**：组件测试全通过；tsc 严格模式零错误；生产构建成功；SPA 经真实 HTTP 可访问且
  API 契约不受影响；后端全量回归绿。

## 验收记录

| 版本 / 提交 | 环境 / 设备 | 用例 | 预期与实测 | 证据引用 | 结论 | 缺陷 / 复测人 |
|---|---|---|---|---|---|---|
| feat/W12-web-skeleton | jsdom + MSW 模拟后端 | 登录页：成功/失败 | 预期：成功后 CSRF 令牌写入 sessionStorage 并跳转；失败展示后端错误；实测：一致 | login.test.tsx（2 用例） | 模拟通过（MSW，非真实后端） | 无 |
| 同上 | jsdom + MSW | 任务列表与创建 | 预期：列表渲染；提交创建自动携带 Idempotency-Key，成功后输入框清空；实测：一致 | tasks.test.tsx（2 用例） | 模拟通过 | 无 |
| 同上 | jsdom + MSW | 任务详情：快照/命令/SSE | 预期：渲染状态快照与可用命令；取消命令携带 If-Match；SSE 事件按类型渲染；实测：一致 | task-detail.test.tsx（3 用例） | 模拟通过（SSE 为 FakeEventSource） | 无 |
| 同上 | jsdom + MSW | 项目详情：清单/上传/下载 | 预期：成果清单与下载链接渲染；选择文件触发 multipart 上传并自动携带 Idempotency-Key；实测：一致 | project-detail.test.tsx（2 用例） | 模拟通过 | 无 |
| 同上 | 真实工具链 | 类型检查与生产构建 | 预期：tsc --noEmit 零错误；vite build 成功；实测：通过（产物 js 306.81 kB / gzip 96.07 kB） | make web-typecheck、make web-build | 真实通过 | 无 |
| 同上 | 真实 TestClient + 真实 dist | SPA 挂载集成 | 预期：/ 返回 index.html；前端路由（/tasks/abc）回退 index.html；/api/v1/* 未知路径仍返回 JSON 404；实测：一致（3 用例） | tests/integration/test_web_spa.py | 真实通过 | 无 |
| 同上 | 真实 HTTP + 公网域名 + 真实 API/DB | 公网冒烟 | 预期：/ 与 /tasks/p1 返回 200 HTML；/docs 200；未认证 /api/v1/tasks 401；登录后任务列表 200；实测：全部一致 | docs/acceptance/evidence/2026-12-28-W12-skeleton-regression.log | 真实通过 | 无 |
| 同上 | 后端全量回归 | make ci | 预期：lint/mypy/单元 157/集成 37/契约/密钥扫描全绿；实测：一致 | 同上证据日志 | 真实通过 | 无 |
| 同上 | 真实浏览器（Playwright 未落地） | 浏览器端真实交互 E2E | 预期：与组件测试一致 | — | 未验证：Makefile test-e2e 如实未落地，随 W12 完整阶段 | 无；W12 完整阶段复测 |
| 同上 | 真实设备 360×800 / 1440×900 | 移动端与桌面端体验 | 预期：布局可用、触控可用 | — | 未验证：真实设备复测随 W12 完整阶段 | 无；W12 完整阶段复测 |
| 同上 | 真实设备 | PWA 安装与离线用例 | 预期：可安装；离线可读缓存 | — | 未验证：骨架仅提供 manifest，SW 推迟（ADR-0004 第 8 条） | 无；W12 完整阶段复测 |

## 回归与门禁

- make ci 全绿：lint/格式/mypy（39 文件）/单元 157 项/集成 37 项（新增 SPA 挂载 3 项）/
  contract-check（OpenAPI 快照未变，catch-all 路由 include_in_schema=False）/密钥扫描。
- 前端门禁：make web-typecheck（tsc 严格）/web-test（vitest 9/9）/web-build 全绿；
  W13 将纳入 CI 流水线（Makefile 已备 web-* 目标）。
- 过程中修复：deploy/dev-services.sh 启动行残留损坏字符（历史 heredoc 事故遗留，已随本分支修复）；
  openapi-typescript 与 TS7 不兼容以隔离 TS5 生成规避（issue #18，ADR-0004 第 3 条）。
- 仍未落地的门禁（如实退出非零）：test-e2e（W12 完整）、eval-offline（W13/Q06）、
  smoke-staging（W13）、backup-verify（W13）。

## 结论

**W12 骨架阶段验收通过（代码级）**：组件测试 9/9（MSW 模拟，如实标记）、类型检查与生产构建通过、
SPA 挂载经真实 TestClient 与公网真实 HTTP 验证、后端全量回归绿、API 契约未受影响。
未验证项如实标记：浏览器真实 E2E、真实设备体验、PWA 安装与离线用例（均随 W12 完整阶段）。
无 P0/P1/P2 缺陷；无安全要求降级（CSRF/幂等/会话契约在前端侧完整落地并由测试守卫）。

## 复测人

浏览器 E2E 与真实设备复测随 W12 完整阶段；当前由 AI 受托执行并留证据。
