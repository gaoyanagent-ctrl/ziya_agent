# 集成矩阵（W00 基线）

**日期** 2026-12-27 ・ 状态：真实通过 / 模拟通过 / 失败 / 未验证。
「真实通过」仅指探测当日接口可用，不代表已通过对应工单验收。

| 依赖 | 接口 | 探测结果 | 状态 | 缺口与替代路径 | 相关工单 |
|---|---|---|---|---|---|
| Spark 对话 | POST /v1/chat/completions | 200，content+reasoning_content | 真实通过 | 上下文上限未知 | W04 |
| Spark 流式 | stream:true SSE | 50 块，首块 620 ms | 真实通过 | — | W04 |
| Spark 工具调用 | tools 参数 | 原生 tool_calls | 真实通过 | — | W04、W07 |
| Spark JSON 模式 | response_format | 合法 JSON | 真实通过 | json_schema 严格模式未测 | W04 |
| Spark embeddings | /v1/embeddings | 1024 维 | 真实通过 | — | B02（后续） |
| OCR | /v1/ocr（paddleocr-local） | 端到端识别正确 | 真实通过 | — | W08、W10 |
| 拾页读 | kb_search/get_document/get_block/list | 读取正常，引用可解析 | 真实通过 | — | W06 |
| 拾页写 | kb_create_note 等 | 工具已暴露，未写入 | 未验证 | W06 可丢弃资料联调；需专用最小权限令牌 | W06 |
| 拾页 ask/fetch | kb_ask、kb_add_url | scope 默认不签发 | 未验证 | 需用户批准；kb:ask 产生费用 | W06 可选 |
| 商业模型 | — | 未配置 | 失败（缺授权） | 模拟服务 + 录制夹具 | W04 |
| 搜索 API | — | 未配置 | 失败（缺授权） | 模拟服务 + 网页夹具 | W08 |
| 隔离执行节点 | — | 无 | 失败（缺失） | 接口先行 + 固定夹具；不运行未知代码 | W09、W08 |
| 浏览器（Playwright） | — | 未安装 | 未验证 | W08 内安装并验证沙箱 | W08 |
| PostgreSQL | — | 本机无实例 | 未验证 | Compose 自建，W01 起 | W01 起 |
| LangGraph 检查点 | langgraph-checkpoint-postgres | 3.3.0 可装可导入（需 psycopg[binary]） | 模拟通过 | 未对真实 PG 跑通 | W03 |
| HTTPS 入口（Caddy） | — | 未部署 | 未验证 | 本地同源开发 | 部署阶段 |
| 手机访问 | — | 方案未定 | 未验证 | 需用户确认网络路径 | W12、部署 |
| 备份目的地 | — | 未指定 | 未验证 | 用户确认后配置 | W13 |

## 探测复现方式

- Spark/OCR 探测脚本：临时存放于 /tmp（一次性，不入库）；正式契约测试在 W04 以
  tests/contract 固化。密钥读取自 ~/.codex/emerald.key，探测输出不含明文。
- 拾页探测：经 Codex 会话内 MCP 工具 kb_list_documents / kb_get_document 完成，
  读取《MCP 使用文档》（doc_id 3d827dd3-874c-4977-9471-4a7de8bfc22f，v5）获取能力清单。
- 依赖兼容验证：uv venv（Python 3.12）安装 langgraph 1.3.6、langgraph-checkpoint-postgres
  3.3.0、psycopg[binary] 3.3.11、fastapi 0.169.0、httpx 0.29.0、pydantic 2.14.4、
  sqlalchemy 2.1.10、argon2-cffi 25.1.0、croniter 8.0.1、nbformat 5.11.1、pytest 9.2.0、
  pytest-asyncio 1.5.0，全部导入成功。
- 前端版本快照（npm registry，2026-12-27）：react 19.3.1、vite 8.4.6、typescript 7.1.2、
  @tanstack/react-query 5.108.11、vitest 5.1.2、@testing-library/react 16.3.3、
  react-router 8.5.5。W12 搭建时锁定并验证组合兼容性。
