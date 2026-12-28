# ADR-0004 · W12 交互客户端骨架技术决策

- **状态** 已采纳（2026-12-28）
- **范围** M12 交互客户端（W12 骨架阶段）；影响 W12 完整实现、W13 CI 接入、W14 学习助手 UI 与 W15 发布验收
- **依据** Atlas-02 §4 M12，Atlas-03 W12 工单与 AT12 用例，issue #8/#9/#18

## 决策

1. **包管理用 npm 而非 pnpm**：issue #8 预判 pnpm 未安装；corepack 启用需额外下载且受镜像策略影响，
   骨架阶段减少变量，改用 npm + package-lock.json，registry 统一 npmmirror（registry.npmmirror.com）。
   后续如需统一 pnpm，随 W13 迁移并单独记录。
2. **技术栈与版本**：apps/web 独立前端工程；Vite 8.4 + React 19.3 + TypeScript 7.1（strict）；
   react-router 8（BrowserRouter + RequireAuth 守卫）；@tanstack/react-query 5 作数据层；
   测试栈 vitest 5（globals）+ jsdom 31 + Testing Library + MSW 3。Node v22.22.1 / npm 9.2.0。
3. **TS7 兼容边界（issue #18）**：tsc、vite、vitest 与 TS 7.1.2 均验证通过；
   但 openapi-typescript 7.13 的 JS API 与 TS7 不兼容（ts.factory undefined）。
   处置：scripts/gen-types.sh 在隔离临时目录以 typescript@5.9.3 生成 src/api/schema.d.ts，
   生成产物提交入库；后端契约仍由 contract-check（OpenAPI 快照）守卫，前端类型仅辅助。
4. **CSRF 与会话**：令牌存 sessionStorage（键 atlas_csrf_token，标签页关闭即清）；
   apiRequest 对所有非 GET 请求附加 X-CSRF-Token；写操作同时携带 Idempotency-Key（crypto.randomUUID）。
   与 W01 后端「会话 Cookie + 自定义头双提交」契约对齐。登出：找到 current 为真的会话后 DELETE。
5. **数据层约定**：react-query hooks 与后端端点一一对应（sessions/tasks/projects/artifacts/SSE）；
   任务命令携带 If-Match（无引号版本号，412 时提示刷新）；SSE 用 EventSource 按事件类型
   addEventListener（task.created/status、step.*、approval.requested、input.requested、
   artifact.ready、task.finished、reset），收到 reset 后全量失效相关查询。
6. **测试策略 MSW 优先**：组件测试用 MSW handlers 模拟后端，handler 同时校验
   Idempotency-Key / If-Match 缺失即 400（契约加严在测试侧可见）；真实浏览器 E2E（Playwright）
   属 W12 完整阶段，Makefile test-e2e 门禁如实保持未落地退出码。组件测试结论按「模拟通过」标记。
7. **SPA 托管由 uvicorn 承担**：create_app 在全部路由之后注册 catch-all：/api/ 前缀仍返回
   JSON 404（错误契约不变）；apps/web/dist 下存在的静态文件按 FileResponse 返回（resolve 后
   必须仍位于 dist 内，防路径穿越）；其余路径回退 index.html 支持前端路由直开与刷新。
   仅当 dist/index.html 存在时生效；路由 include_in_schema=False，OpenAPI 快照不变。
   同源部署使会话 Cookie、CSRF 与 CORS 配置保持最简（无需跨域）。
8. **PWA 仅 manifest**：提供 manifest.webmanifest（名称/图标/theme-color #1f2937）作为可安装入口；
   Service Worker 离线缓存推迟到 W12 完整阶段（AT12 离线用例），骨架不引入缓存一致性风险。
9. **样式移动优先**：360×800 为基准布局，桌面自适应；真实设备（360×800 手机 / 1440×900 桌面）
   复测在验收记录中如实标记未验证，随 W12 完整阶段补做。

## 后果

- 正面：前端骨架可独立开发测试（MSW），也可由同一 uvicorn 进程直接 serving，公网入口单一。
- 代价：openapi-typescript 需隔离 TS5 生成（脚本已固化）；npm 与未来 pnpm 的 lockfile 差异需迁移成本。
- 风险：SPA catch-all 若误伤 API 路由会破坏 JSON 契约——已用前缀判断 + 集成测试（test_web_spa.py）守卫。

## 备选方案

- pnpm/corepack：启用链路多一层不确定性，骨架阶段不引入（见第 1 条）。
- 独立静态服务器（nginx 直接 serving dist）：需要远端同步构建产物，且引入跨域配置；当前 frp+uvicorn
  拓扑下同源 serving 更简单，W13 如引入 CDN/静态托管再评估。
- Service Worker 全离线：与任务事件实时性冲突面大，推迟到完整阶段按 AT12 用例设计。
