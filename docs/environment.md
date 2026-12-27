# W00 环境核查记录

**日期** 2026-12-27 ・ **执行人** ziya-agent（Codex，受 gaoyan 委托）・ **工单** W00
**状态标签约定** 真实通过 / 模拟通过 / 失败 / 未验证。每项附证据与复现方式。

## 1. 宿主机基线（实测）

| 项 | 实测值 | 备注 |
|---|---|---|
| 主机 | gyoldserver，Ubuntu 26.04.1 LTS，内核 7.0.0-48-generic，x86_64 | 共享开发服务器 |
| CPU | 16 核 | |
| 内存 | 30 GiB 总 / 21 GiB 可用（探测时点） | 文档假设的「云电脑 8 GB」不是本机；容量门禁 Q02 须在目标部署机重测 |
| 磁盘 | 913 G 总 / 278 G 可用（68% 已用） | 80% 告警线尚有距离；备份目的地未定 |
| 当前用户 | gaoyan | |

**重要观察**：本机为共享服务器，运行着多个其他项目的容器（iaos-*、auto-ontology、local-llm 等）。
Atlas 的容器一律使用独立 compose project 名称与内部网络，不触碰、不复用他人容器与端口。

## 2. 工具链（实测版本，2026-12-27）

| 工具 | 版本 | 状态 |
|---|---|---|
| git | 2.53.0 | 真实通过（仓库已初始化，main 分支） |
| Docker / Compose | 29.1.3 / 2.40.3 | 真实通过，docker 服务 active |
| uv | 0.14.0 | 真实通过 |
| CPython（uv 管理） | 3.12.16 已安装；系统 python3 为 3.14.4 | 项目锁定 3.12（见 ADR-0001） |
| Node.js | v22.22.1（LTS） | 真实通过 |
| npm | 9.2.0 | 真实通过 |
| pnpm | 未安装；corepack 0.24.0 可用 | W12 用 corepack 启用并锁定 |
| PostgreSQL（本机） | 无本地实例 | 以 Docker Compose 自建，端口不对宿主机发布 |
| podman / 虚拟化嵌套 | 无 podman；容器内隔离能力未验证 | 影响 W09 隔离方案选型 |

## 3. 依赖探测记录

### 3.1 Spark 模型 API（myllmapi.naturedao.tech）—— 真实通过

端点 OpenAI 兼容，鉴权 Bearer（密钥文件 ~/.codex/emerald.key，不入库）。
模型别名 emerald，实际后端为 **qwen4 推理模型**；embeddings 模型名 embedding。

| 能力 | 结果 | 证据（2026-12-27） |
|---|---|---|
| 模型列表 | 通过 | GET /v1/models → emerald |
| 普通对话 | 通过 | 200，1.2 s；返回 message.content 与 reasoning_content 两字段 |
| 流式 SSE | 通过 | 50 个数据块，首块 620 ms，总 1.4 s |
| 原生工具调用 | 通过 | tools 参数生效，返回标准 tool_calls（get_weather 示例） |
| JSON 模式 | 通过 | response_format=json_object 返回合法 JSON |
| Embeddings | 通过 | /v1/embeddings，1024 维 |
| OCR | 通过 | /v1/ocr 经 paddleocr-local 端到端验证，图标文字识别正确，1.7 s |
| 错误格式 | 通过 | OpenAI 风格 {"error":{"message":...}}；无效密钥 401，未授权模型 403 |
| 上下文上限 | **未验证** | 未做压测；需服务方文档或受控探测 |
| 限流行为 | **未验证** | 避免 hammering，未探测 |
| 计费/价格 | 未验证 | 无报价接口，用量按响应 usage 记录，价格未知记 null |

**对设计的影响**：qwen4 为推理模型，reasoning_tokens 计入 completion_tokens；
max_tokens 预算不足时 content 为 null（实测 20 token 时复现）。M04 上下文预算必须
为推理输出预留空间，且「输出校验失败重试」逻辑要区分 content 为空与格式错误。

### 3.2 拾页知识库（knowledge.naturedao.tech/mcp）—— 读真实通过，写未验证

MCP streamable-HTTP，Bearer 令牌鉴权。服务不在本机（127.0.0.1:8766 不可达），
走公网 HTTPS；无令牌请求返回 401（预期）。库内现有 6 篇文档。

已验证（真实通过，2026-12-27）：
- kb_list_documents、kb_get_document 读取正常；引用格式 kb://personal/{doc_id}/v{rev}/b{block}。
- 能力清单来自库内权威文档《MCP 使用文档》（doc 3d827dd3，v5）：
  九个工具（search/get_document/get_block/list_documents/ask/create_note/update_note/add_url/delete_document），
  四个 scope（kb:read、kb:write、kb:ask、kb:fetch）。
- kb_create_note 默认 rag=false、inbox=true，与设计的「默认不外发、收件箱待整理」一致。
- kb_update_note 以 rev 作乐观锁，版本冲突返回明确提示——满足设计的版本冲突处理要求。
- kb_add_url 有 SSRF 防护（仅公网 HTTPS，禁内网/回环/跳转）。

未验证 / 缺口：
- **写路径（kb_create_note 等）未做真实写入验证**——留待 W06 用可丢弃测试资料联调，
  避免在 W00 阶段污染用户知识库。
- 当前会话令牌的实际 scope 未确认；W06 前需签发 Atlas 专用最小权限令牌。
- 令牌即所有者权限，无条目级授权（个人单库现状），适配器需按此假设做权限过滤。
- kb:ask 产生费用并外发问题与召回片段；kb:fetch 抓取公网——默认不启用。

### 3.3 网络 —— 部分通过

| 项 | 结果 |
|---|---|
| 公网出口 | 真实通过：pypi.org 200，registry.npmjs.org 200 |
| 代理环境变量 | 无（env 中无 proxy 变量） |
| Spark / 拾页可达性 | 真实通过（见 3.1、3.2） |
| 私网 HTTPS 入口（Caddy） | 未部署；本地同源开发，禁止临时公开未保护端口 |
| 手机访问方式 | 未验证；需用户确认局域网/内网穿透方案 |

### 3.4 商业模型与搜索 —— 缺失

无 API 权限配置、无测试额度记录。按设计：录制脱敏响应做模拟，未授权前禁止真实收费调用。

### 3.5 隔离执行节点 —— 缺失

无独立执行器、无预览域。按设计回退：W09 先交付接口与夹具演示，只允许生成代码文本
与固定夹具，不运行未知代码；真实隔离节点到位前 build 类任务保持功能开关关闭。

### 3.6 发布与授权 —— 待用户确认

用户审批范围、数据保留策略、备份目的地、事故联系人均未指定。
当前仅生成部署模板，不做生产切换。

## 4. 环境差距表（缺失项 → 继续方式）

| 差距 | 继续方式 | 阻塞的工单 |
|---|---|---|
| 无独立 PostgreSQL 实例 | Docker Compose 自建（内部网络），W01 落地 | W01 起全部 |
| 无商业模型/搜索授权 | 模拟服务 + 录制夹具 | W04 真实回退、W08 搜索 |
| 无隔离执行节点 | 接口先行 + 夹具演示；不运行未知代码 | W08 浏览器、W09 |
| 无 Caddy/HTTPS 入口 | 本地同源开发；生产前补 | 部署、手机访问 |
| 拾页写路径未验证 | W06 可丢弃资料联调 | W06 |
| 备份目的地未定 | 模板先行；用户确认后配置 | W13 |
| 宿主为共享服务器 | 独立 compose project、不发布数据库端口、端口避让 | 全部 |

## 5. 安全观察（记录在案，不擅自修改）

1. 本机多个他人服务端口绑定 0.0.0.0（5433 PostgreSQL、6379 Redis、9000 MinIO、4222 NATS 等）。
   不属于本项目资产，不改动；已登记 issues.md 提请用户关注。
2. Atlas 自身约束：数据库端口不对宿主机发布；SSE 与 API 仅经入口代理暴露；
   探测用的 emerald.key 与拾页令牌只以文件路径引用，任何输出与提交不得包含明文。
