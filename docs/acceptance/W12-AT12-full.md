# W12 验收记录 · AT12 完整交互客户端

- **工单 / 模块 / 验收**：W12-full / M12 交互客户端（R12）/ AT12
- **版本 / 提交**：feat/W12-full 分支（基于 main 75b3de8=W08 合并点；
  逐提交见 git log，均为 W12 前缀中文说明）
- **环境**：gyoldserver 共享开发机；uv + CPython 3.12.16；Node 22 + npm
  （react 19 / react-router 8 / @tanstack/react-query 5 / react-hook-form 7 +
  zod 4 + @hookform/resolvers / msw 3 / vitest 5 / vite 8 / typescript 7）
- **AT12 操作**（Atlas-03）：桌面与移动视口走查全部页面；断网、事件缺口、
  版本冲突、离线批准拦截。
- **通过条件**：360px 宽度无横向溢出；状态有符号/文字表达；断网只展示离线
  提示，批准不可离线排队发送；事件缺口自动补史；409 冲突展示最新内容。

## 交付物映射

| 交付物 | 落地位置 |
|---|---|
| 页面全集 | apps/web/src/pages/：HomePage（今日概览/待办/健康卡）、ChatPage（RHF+Zod 发起 + 附件 + 模型状态诚实说明）、KnowledgePage（检索/受限引用/记忆/笔记草稿→确认→回执）、SchedulesPage（列表下三次触发/编辑/暂停恢复/删除二次确认）、SettingsPage（健康/设备会话吊销二次确认/通知收件箱）、TasksPage 与 TaskDetailPage 升级、LoginPage RHF+Zod 化 |
| 诚实占位页 | apps/web/src/pages/PlaceholderPages.tsx（学习/技能/模型：未接入徽章 + 计划说明，禁止虚构后端状态） |
| PWA 离线壳 | apps/web/public/manifest.webmanifest + sw.js（导航网络优先/静态缓存优先/API 一律不缓存）+ icons 三枚；main.tsx 守卫式注册 |
| 事件流缺口恢复 | apps/web/src/api/events.ts（EventBuffer 纯逻辑：seq 去重/缺口判定/回拨）+ hooks.ts useTaskEvents v2（?after 重连 + 缓存刷新 + 补史计数） |
| 安全 Markdown | apps/web/src/components/Markdown.tsx（React 元素渲染、无 innerHTML、链接协议白名单、rel=noopener） |
| 状态与通用组件 | StatusBadge（符号+文字+色调）、PageState（加载/失败重试/空态）、OfflineBanner（role=status）、useOnlineStatus |
| 样式与移动优先 | apps/web/src/styles.css（CSS 变量、≤480px 单列、按钮 ≥44px、:focus-visible）+ src/styles/ui.module.css（CSS Modules） |
| 路由与登出 | App.tsx 全部路由 + 顶栏导航 + OfflineBanner；auth.tsx 登出 queryClient.clear() |

## 验收记录

| 版本 / 提交 | 环境 / 设备 | 用例 | 预期与实测 | 证据引用 | 结论 | 缺陷 / 复测人 |
|---|---|---|---|---|---|---|
| W12-full 分支 | jsdom + MSW | 事件缓冲纯逻辑 | 预期：连续接受/重复丢弃/游标恢复/缺口判定/回拨重放去重/有序输出；实测：一致（6 项） | src/__tests__/events.test.ts | 通过 | 无 |
| W12-full 分支 | jsdom + EventSource 桩 | 缺口自动补史 | 预期：seq 跳号 → after=缺口起点-1 重连 → 重放去重 → 页面显示补史计数；实测：一致 | src/__tests__/task-events.test.tsx | 通过 | 无 |
| W12-full 分支 | jsdom + MSW 409 | 版本冲突处理 | 预期：409 VERSION_CONFLICT → 冲突横幅 + 自动刷新快照，不显示原始报错；实测：一致 | src/__tests__/version-conflict.test.tsx | 通过 | 无 |
| W12-full 分支 | jsdom | 离线纪律 | 预期：离线展示横幅；批准/拒绝禁用（不可离线排队）；在线恢复可用；实测：一致 | src/__tests__/offline.test.tsx | 通过 | 无 |
| W12-full 分支 | jsdom | Markdown 安全 | 预期：原始 HTML 纯文本化（无 script/img 元素）；javascript:/data:/相对地址不成链接；https 带 rel=noopener；safeHref 白名单；实测：一致（6 项） | src/__tests__/markdown.test.tsx | 通过 | 无 |
| W12-full 分支 | jsdom + MSW | 对话页 | 预期：Zod 校验拦截短目标；提交携带幂等键无错误；模型状态来自 /health 且明示多轮后端未接入；实测：一致 | src/__tests__/chat.test.tsx | 通过 | 无 |
| W12-full 分支 | jsdom + MSW | 计划页 | 预期：下三次触发 + 时区渲染；非法 cron 拦截；暂停 PATCH；删除二次确认；实测：一致（4 项） | src/__tests__/schedules.test.tsx | 通过 | 无 |
| W12-full 分支 | jsdom + MSW | 设置页 | 预期：健康集成状态（执行器离线→失败徽章）；非当前设备吊销二次确认；通知标记已读后按钮消失；实测：一致（3 项） | src/__tests__/settings.test.tsx | 通过 | 无 |
| W12-full 分支 | jsdom + MSW | 知识页 | 预期：受限引用单独隔离展示（受限徽章）；kb:// 引用可见；空关键词 Zod 拦截；笔记确认入库出收件箱回执；实测：一致（3 项） | src/__tests__/knowledge.test.tsx | 通过 | 无 |
| W12-full 分支 | jsdom + MSW | 首页与占位页 | 预期：概览/待办/快捷入口渲染；学习/技能/模型页显示未接入与计划（W14/ATLAS_SPARK_CONTRACT）；实测：一致 | src/__tests__/home.test.tsx；placeholders.test.tsx | 通过 | 无 |
| W12-full 分支 | jsdom + MSW | 既有回归 | 预期：登录/任务/详情/审批/项目详情 13 项原有用例保持通过；唯一预期变更：任务列表状态文案 QUEUED → 排队中（三重表达要求，tasks.test 断言同步更新）；实测：一致 | src/__tests__/*.test.tsx | 通过 | 无 |
| W12-full 分支 | vite build | 生产构建 | 预期：tsc --noEmit 零错误、vite build 成功（258 模块）；实测：一致 | docs/acceptance/evidence/2026-12-28-W12-regression.log | 通过 | 无 |
| W12-full 分支 | 视口模拟（非真机） | 360px 移动布局 | 预期：≤480px 单列、表格滚动容器、按钮 ≥44px（CSS 媒体查询与样式实现）；实测：样式与测试断言一致；**未在真实移动设备走查**（诚实标记 #28） | src/styles.css | 模拟通过 | 真机走查待 W15/E04 |
| W12-full 分支 | 无（未做） | 移动/桌面操作录屏 | Atlas-03 交付物要求录屏；本轮以组件测试 + 视口模拟 CSS 替代，**未录制真实屏幕视频**（诚实标记 #28） | — | 未验证 | 待用户提供设备或 W15 补录 |

## 回归与门禁

- make ci 全绿：单元 431（+1 skip）、迁移 3、集成 112（+1 skip）、web 47
  （13 → 47，新增 34）、tsc、vite build、OpenAPI 快照检查；证据
  docs/acceptance/evidence/2026-12-28-W12-regression.log。
- 密钥扫描通过；无新增依赖风险项（react-hook-form/zod/@hookform/resolvers
  均为广泛使用库，npm audit 0 漏洞）。

## 诚实标记汇总

1. 对话式多轮后端未接入：对话页提交为标准任务（kind=chat），页面明示。
2. 学习/技能/模型为诚实占位页（后端 API 未提供；学习 W14、模型契约 W13）。
3. 录屏与真机 E2E 未做（视口模拟 + 组件测试替代）→ issues.md #28。
4. SW 缓存/离线策略未经真实浏览器（iOS Safari/Android Chrome）验证，
   jsdom 环境跳过 SW 注册 → W15 冒烟复测。

## 复测人

- 代码级复测：ziya-agent（本记录）；用户验收走查：gaoyan（待）。
