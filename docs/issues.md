# 问题清单

分级：P0 安全/数据事故 ・ P1 核心路径阻断 ・ P2 有替代路径 ・ P3 体验/备注。
每项记录发现日期、影响、处置与状态。

| # | 级别 | 问题 | 发现 | 影响与处置 | 状态 |
|---|---|---|---|---|---|
| 1 | P2 | 共享主机上多个他人服务端口绑定 0.0.0.0（5433/6379/9000/4222 等） | W00 2026-12-27 | 非本项目资产，不擅自改动；已提请用户评估防火墙收敛。Atlas 自身数据库不发布到宿主机 | 已记录，待用户确认 |
| 2 | P2 | 宿主机非文档假设的 8 GB 云电脑（实测 30 GiB/16 核） | W00 | Q02 容量门禁须在目标部署机重测；本机数据仅作开发参考 | 待部署机确认 |
| 3 | P2 | Spark（qwen4）上下文上限与限流行为未知 | W00 | W04 已按保守口径落地：输出预算保留 30%（最低 256 token）+ 工具空间预留；探测不压测（避免 hammering），上限与限流行为仍待服务方文档或受控探测 | 待信息（W04 保守设计已落地） |
| 4 | P3 | qwen4 为推理模型：max_tokens 不足时 content 为 null | W00 实测 | W04 已落地：输出预算为思维链预留空间；finish_reason=length 与格式错误区分处理（前者 TOKEN_BUDGET_EXCEEDED 提示提高预算，后者修正最多一次）；reasoning_tokens 单独记录于 usage | 已处置（W04 落地） |
| 5 | P2 | 拾页当前令牌 scope 未确认，写路径未验证 | W00 | W06 已真实验证写路径：scripts/kb_write_probe.py --execute 恰好创建一条 inbox=true、rag=false 可丢弃笔记，回读 verify_count=1，删除清理成功（evidence/2026-12-28-W06-kb-write-probe.json）；令牌仍只以文件路径出现；专用最小权限令牌签发仍建议（当前令牌含写权限，范围未最小化）；kb:ask/kb_add_url 未启用（费用与外发需用户批准） | 已处置（写路径真实验证；令牌最小化待用户） |
| 6 | P2 | 无隔离执行节点 | W00 | W09 已交付夹具级 Docker 执行器（仅已审核夹具、功能开关默认关闭、无合格节点诚实拒绝 SANDBOX_UNAVAILABLE）+ 五夹具真实验证 + 销毁记录；真实独立隔离节点到位后接入同一端口 | 部分处置（夹具级已交付，真实节点待提供） |
| 7 | P2 | 商业模型与搜索 API 未授权 | W00 | W04 云供应商以 HTTP 模拟器接入（ProviderSpec.simulated=true，探测结论 simulated，.example.invalid 域名不真实到达）；未授权禁止真实收费调用。2026-12-31 用户授权独立联网搜索服务（search.naturedao.tech，SearXNG+网关，部署源码 services/agent-search）：Agent 已按同意门禁接入（research+public+web.public.read 授权记录于 task.created，Worker 校验后才真实外发，缺授权诚实失败），真实冒烟通过（集成同意矩阵 3 项+真实服务端到端 SUCCEEDED、报告 simulated=false）；商业模型 API 仍未授权 | 部分处置（搜索服务已接入并真实验证；模型 API 待授权） |
| 8 | P3 | pnpm 未安装（corepack 可用） | W00 | W12 实际采用 npm + package-lock.json（ADR-0004 第 1 条），pnpm 迁移推迟至 W13 评估 | 已处置（采用替代方案） |
| 9 | P3 | TypeScript 7 / Vite 8 为新主版本 | W00 探测 | W12 验证：tsc/vite/vitest 组合通过；openapi-typescript 不兼容另记 #18 | 已处置 |
| 10 | P2 | 手机访问网络路径未定（局域网/穿透） | W00 | 需用户确认；不影响本地开发 | 待用户确认 |
| 11 | P3 | git 全局身份未配置 | W00 | 仓库内已设本地身份 ziya-agent；提交记录注明 AI 受托执行 | 已处置 |
| 12 | P3 | PyPI 官方源本机下载极慢（约 50KB/s），依赖安装超时 | W01 2026-12-27 | 改用清华镜像（UV_DEFAULT_INDEX）重新锁定；uv.lock 现含镜像 URL，其他环境构建镜像时需注意可移植性；W13 CI 工作流复用同一锁文件，runner 侧镜像可达性待首次运行实测 | 已处置 |
| 13 | P3 | starlette 1.x（FastAPI 0.169 搭配）API 变化：get_list→getlist；TestClient httpx 弃用警告 | W01 | W01 已适配；依赖升级时关注上游变化 | 已处置 |
| 14 | P3 | alembic prepend_sys_path DeprecationWarning（未配置 path_separator） | W01 | alembic.ini 已加 path_separator = os，警告消除（W02 验证） | 已处置 |
| 15 | P3 | SSE 仅经 TestClient 流式读取验证，未经真实 HTTP 服务器/反向代理 | W02 2026-12-27 | TestClient 不经过真实套接字与代理缓冲；W13 预发冒烟复测断线重连与心跳穿透 | 待 W13 |
| 16 | P3 | ci-secret-scan 的 git grep 只扫描已跟踪文件，新增未跟踪文件需手动补扫 | W01 | W01/W02 已手动 grep 补扫（无命中）；提交后自动纳入 | 已处置 |
| 17 | P3 | W10 multipart 上传/鉴权下载原仅经 TestClient 验证 | W10 2026-12-28 | 2026-12-28 已经公网域名 ziya.naturedao.tech（nginx+frp→本机 uvicorn）真实验证：登录、上传 201、鉴权下载（附件头/no-store/nosniff）、导出、SSE 实时事件均通过；浏览器端体验与断线重连细节仍待 W12/W13 | 部分处置，余 W12/W13 |
| 18 | P3 | openapi-typescript 7.13 JS API 与 TypeScript 7 不兼容（ts.factory undefined） | W12 2026-12-28 | scripts/gen-types.sh 以隔离临时目录 typescript@5.9.3 生成 schema.d.ts，生成产物提交入库；后端契约仍由 contract-check 守卫（ADR-0004 第 3 条）；W13 另发现其对等依赖（typescript ^5.x）导致 npm ci ERESOLVE，已移除 apps/web 冗余 devDependency（工具仅隔离脚本使用） | 已处置（规避方案） |
| 19 | P3 | gen-types.sh 仓库根路径计算错误（../.. 解析到 apps/ 而非仓库根），W05 契约更新时暴露 | W05 2026-12-28 | 修正为 ../../..；类型生成恢复正常（schema.d.ts 已含审批端点类型）；W12 期间未触发或因调用路径差异 | 已处置 |
| 20 | P1 | Worker 独立进程未导入 atlas.graphs.graph → 图版本注册表为空 → 所有任务失败 GRAPH_VERSION_UNSUPPORTED | W03 2026-12-28 | 故障注入脚本首次运行暴露（18 项中 4 项失败）；集成测试因直接导入图模块而掩盖。修复：worker.py 显式 register_default()（幂等）；复测故障注入 18/18 通过、集成 13/13 通过 | 已处置 |
| 21 | P2 | 事务纪律泄漏：claim_next 无候选分支与回收「跳过」分支未结束事务（持 ACCESS SHARE/行锁，阻塞后续 TRUNCATE/DDL 造成挂起）；集成测试 harness 会话未关闭 | W03 2026-12-28 | 修复：提前返回路径显式 rollback；测试侧 autouse 夹具统一关闭 harness 会话；AT03 集成 13 项与故障注入全量复测通过 | 已处置 |
| 22 | P3 | W07 诚实标记汇总：真实 MCP（拾页）接入未验证（待 W06 令牌，#5）；工具大结果 data_ref 联动未落地（样例全部内联小结果）；ToolGateway 图编排挂接未落地（W03 图暂用假工具 atlas/graphs/tools.py；NEEDS_APPROVAL 审批消费待图编排经 W05 ApprovalService.execute_approved 接入） | W07 2026-12-28 | 网关/端口/审核门已交付并经单元与集成验证；联动项随 W09/W14 前置图挂接工单落地后复测 | 待后续工单 |
| 23 | P3 | W09 诚实标记汇总：build 子图（LangGraph）挂接与 Worker 消费未落地（W09 交付应用层 BuildService + 执行端全套，API/图编排随后续工单）；模型驱动自动代码修复未落地（随 E04 旅程）；依赖准备阶段未落地（夹具仅标准库，非空依赖诚实拒绝）；截图交付以测试报告文本替代（容器无图形界面）；W09b 网页测试联调随 W08 浏览器适配器 | W09 2026-12-28 | ADR-0009 第 6/8 条与验收记录 W09-AT09.md 诚实标记汇总；各联动项落地后复测 | 待后续工单（E04/W08/图编排） |
| 24 | P3 | W06 诚实标记汇总：知识检索图编排挂接未落地（W06 交付端口 + 服务 + API，工作图消费随图编排工单）；语义召回待授权语料（§M06 后续）；笔记草稿存储为进程内共享（单进程部署满足，多 worker 需持久化草稿表）；令牌范围未最小化（#5 关联） | W06 2026-12-28 | ADR-0010 第 4/8 条与后果节、验收记录 W06-AT06.md 诚实标记汇总；各联动项落地后复测 | 待后续工单（图编排/多 worker/令牌最小化） |
| 25 | P3 | W11 诚实标记汇总：外部推送渠道适配器未实现（可选能力，投递/退避/重试机制经测试替身验证，未配置时诚实标记不可达）；worker 常驻部署单元（systemd/开机自启/监控告警）未落地（交付 --once 与循环入口 + 真实进程冒烟）；上传事件与 W10 POST /api/v1/uploads 挂钩未落地（handle_upload_event 服务方法 + 去重已验证）；通知同步每轮扫描上限 50 条（极端积压旧任务延迟通知）；时区依赖系统 tzdata | W11 2026-12-28 | ADR-0011 后果节与验收记录 W11-AT11.md 诚实标记汇总；各联动项落地后复测 | 待后续工单（运维部署/文件事件源/W13 发布检查） |

| 26 | P3 | W08 诚实标记：真实 Playwright 隔离浏览器未验证（首版以页面模型夹具模拟交付，截图为最小合法 PNG 模拟字节）；搜索 API 未授权（#7 关联）以录制夹具模拟先行；子图 Worker 挂接未落地（w08-research 已注册，主图 kind=research 分派与 Worker 消费待图编排工单，见 #27）；引用语义支持待人工抽检（固定缺口）；验收未访问真实外网站点（.example.invalid + 127.0.0.1 白名单） | W08 2026-12-28 | ADR-0012 后果节与验收记录 W08-AT08.md 诚实标记汇总；真实浏览器/搜索 API 授权后以同一端口契约接入并真实验证 | 待后续工单（真实浏览器/搜索授权/用户场景联调） |
| 27 | P3 | 调研子图（w08-research）主图分派与 Worker 消费未落地：子图已注册图版本并经 ainvoke 验证（含失败路径），但主图 kind=research 分派、Worker 按版本构建与检查点接线属图编排工单范围，未经 Worker 真实联调 | W08 2026-12-28 | 与 #22（ToolGateway 图编排）、#23（build 子图挂接）、#24（知识检索图挂接）同批随图编排工单落地后复测 | 待后续工单（图编排） |

| 28 | P3 | W12 完整诚实标记：对话式多轮后端未接入（对话页提交标准任务 kind=chat，页面已明示）；学习/技能/模型为诚实占位页（后端 API 未提供，W14/W13 接入）；移动/桌面操作录屏与真机 E2E 未做（以组件测试 + ≤480px 视口模拟 CSS 替代）；SW 缓存/离线策略未经真实浏览器（iOS Safari/Android Chrome）验证 | W12-full 2026-12-28 | ADR-0013 后果节与验收记录 W12-AT12-full.md 诚实标记汇总；录屏/真机走查随 W15 E04 旅程补做，SW 真机验证随 W15 冒烟复测 | 待后续工单（W14/W15） |

| 29 | P3 | W14 诚实标记：主图 kind=learn 分派与 Worker 消费未落地（w14-learn 子图已注册并验证，与 #22/#23/#24/#27 同批图编排）；「关页重启 Worker」以全新服务实例 + 新会话模拟，常驻 Worker 租约释放未真实演练；REST 答题接口与「课程输入统一经任务入口」契约偏差（ADR-0014 第 6 条）；开放题人工评分动作未实现（评分要点已展示）；E03 用户旅程待 W15 | W14 2026-12-28 | ADR-0014 后果节与验收记录 W14-AT14.md 诚实标记汇总；各联动项落地后复测 | 待后续工单（图编排/W15） |

| 30 | P3 | W13 诚实标记：systemd 部署单元为目标机模板未真实演练（当前 frp + uvicorn 直跑）；异机加密备份由主机层工具承担（仓库交付库内备份与演练脚本）；Q02 容量门禁全口径需目标云电脑复测（本地基线为轻量口径：300 请求 p95 9.9ms）；模型契约回归真实运行需用户授权（ATLAS_SPARK_CONTRACT=1 费用门控）；OpenTelemetry 面板未引入（JSON 日志 + trace_id 替代） | W13 2026-12-28 | ADR-0015 后果节与验收记录 W13-AT13.md 诚实标记汇总 | 待用户/目标机（W15 发布检查） |

| 31 | P3 | W16 诚实标记：worker 按用途路由的运行时消费未落地（路由为保存态偏好；provider_specs() 已备网关消费入口，主图分派/Worker 消费与 #22/#23/#24/#27/#29 同批图编排）；路由日志只读展示，当前无真实任务流量属预期空；模型契约测试仍走 CLI 门控（ATLAS_SPARK_CONTRACT=1） | W16 2026-12-28 | ADR-0016 后果节与验收记录 W16-AT16.md 诚实标记汇总；图编排批次落地后复测 | 待后续工单（图编排） |

| 32 | P3 | W17 诚实标记：对话为单轮问答，多轮记忆与流式输出未落地（提交即建任务、Worker 单轮回答）；research/build/learn 的 kind 分派仍走 w03-1 假工具主图（子图 w08-research/w14-learn 已注册，主图分派与 Worker 真实消费与 #22/#23/#24/#27/#29 同批）；dev-services Worker 为 nohup 循环（开发部署），生产常驻以 systemd 模板为准待目标机演练 | W17 2026-12-28 | ADR-0017 后果节与验收记录 W17-AT17.md 诚实标记汇总；各联动项落地后复测 | 部分处置：多轮记忆与流式输出已交付（W19，余项见 #34）；research 分派已交付（W18，#33）；生产常驻待目标机演练 |

| 33 | P3 | W18 诚实标记：learn/build/knowledge 的 kind 分派未接（仍走 w03-1 假工具主图，#29/#23/#24 同批）；真实搜索 API 未授权（#7），录制夹具为模拟先行（UnavailableSearchSource 诚实失败 + research_recordings_path 配置）；真实浏览器未落地（#26）；前端无调研专属页面（报告摘要经任务详情 step 事件呈现）；Worker 内真实外网抓取待部署冒烟 | W18 2026-12-29 | ADR-0018 后果节与验收记录 W18-AT18.md 诚实标记汇总；各联动项落地后复测 | 待后续工单（图编排/搜索授权） |

| 34 | P3 | W19 诚实标记：对话页流式为 delta 拼接 + 轮询兜底（活动任务 SSE），逐 token 节流渲染未做；会话列表/历史侧栏未落地（经 URL ?c= 打开指定会话）；会话谱系查询按树处理但前端维持单链（多分支会话语义未定义）；learn/build/knowledge 分派仍未接（#29/#23/#24/#33 同批）；真实 Spark 流式调用待部署冒烟（费用门控） | W19 2026-12-29 | ADR-0019 后果节与验收记录 W19-AT19.md 诚实标记汇总；各联动项落地后复测 | 待后续工单（会话列表/真实冒烟/图编排） |
| 35 | P1 | 开发审查（2026-12-29）修复清单 A01～A11：A01 核查可缺证据恢复任务、A02 续答请求被契约拒绝、A03 模拟任务可显示成功、A06 部署无调度进程（P1）；A09 数据约束不足（P2）等 | 审查 2026-12-29（交接文档） | 第一批修复已交付（提交 cd7b82f，W20）：A01 核查必须显式结论+有效证据（占位文本 422 拒绝）、UNKNOWN 账本同步与审计、证据受控摘要；A02 命令契约增 input_ref、回复持久化 pending_input 由 Worker 消费一次；A03 模拟工具生产路径默认禁用、能力缺失诚实失败 CAPABILITY_UNAVAILABLE、测试模式标识 simulated；A06 dev-services.sh 纳入 Scheduler 启停；A09 operations.approval_id 唯一索引（迁移 0012，存量冲突检查）。回归：单元 474+1 跳过 / 集成 151+1 跳过（新增 AT20 10 项）/ web 58 / tsc / vite build / contract-check / ruff / mypy 全绿；开发库已迁移、服务已重启冒烟 | 部分处置：A01/A02/A03/A06/A09 已复核；A04/A05/A07/A08/A10/A11 待后续工单与授权；A09 角色分离待核验，表命名差异（conversations/messages/model_calls、resource_slots）仅记录 |

| 36 | P1 | W20 第二轮复查发现 B01/B02/B04：B01 一次核查可同时确认同一任务的多笔 UNKNOWN 操作；B02 续答入库但真实 Worker 消费未证明、learn 图静态边缺陷致 completed 路径也被中断；B04 应用与迁移共用 atlas 超级用户身份，应用身份可改删 app.audit | 复查 2026-12-30（交接文档） | 第二轮修复已交付（提交 cbe14f5/016f301/5563960/ba5a565）：B01 核查按 op_key 逐笔绑定目标操作（未指定 422、不可见 404、非待核查 409 均不改账本），末笔后按全部结果定 QUEUED/CANCELLED，审计关联操作/结论/证据摘要，前端逐笔选择；B02 learn 图接入 Worker 分派（w14-learn）并修复静态边缺陷，material_refs 持久化（迁移 0013），等待/崩溃/重启/旧图拒绝集成 6 项；B04 角色分离脚本 deploy/roles-b04.sql（audit 只增不改删）+ 隔离测试 2 项。回归：单元 474+1 跳过 / 集成 163+1 跳过 / web 61 / tsc / vite build / contract-check / ruff / mypy 全绿；运行库已迁移 0013、服务重启冒烟 | 部分处置：B01/B02/B04 已修复待用户复核；B03 模拟门禁保护保留；B04 生产角色切换待授权；A04/A05/A07/A08/A10/A11 待后续工单与授权 |

## 处置规则

- P0/P1 出现时立即停止相关派发并升级给用户，不带病推进。
- 每项关闭需附证据（日志、回执或复测记录）。
