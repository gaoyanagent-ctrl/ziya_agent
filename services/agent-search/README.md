# Agent Search · 独立联网搜索服务

复制整个目录即可部署。调用方只需 HTTP、服务地址和自己的 Bearer Token。网关不依赖 Ziya、数据库、模型或登录会话。Docker Compose 启动两个容器，只有网关在宿主机回环地址监听。SearXNG 在 Compose 网络内提供检索。

## 公网 Agent 接入

HTTPS 根地址为 [https://search.naturedao.tech](https://search.naturedao.tech/docs)。外部 Agent 使用该地址及专属搜索 Token。请求路径和本机相同。沙箱使用不同凭据，详见[统一接入说明](../edge/README.md)。

## 本机 Agent 接入

| 配置 | 值 |
|---|---|
| API 根地址 | `http://127.0.0.1:18780` |
| 请求 | `POST /v1/search` |
| 认证 | `Authorization: Bearer <该 Agent 的 Token>` |
| 在线契约 | [/docs](http://127.0.0.1:18780/docs) · [OpenAPI](http://127.0.0.1:18780/openapi.json) |
| 推荐超时 | 30 秒 |

当前主机已签发 local-agent 和 ziya 两份凭据。密钥文件在签发账号的 `~/.config/agent-search/clients/`，权限 0600。每个新 Agent 请独立签发，不要复用其他 Agent 的 Token。管理命令从本目录执行。

```bash
python3 tokens.py issue analyst
export AGENT_SEARCH_URL=http://127.0.0.1:18780
export AGENT_SEARCH_TOKEN_FILE="$HOME/.config/agent-search/clients/analyst.token"
python3 client.py 'Python 官方文档' --limit 3 --content
```

[client.py](client.py) 是可单独复制的 Python 标准库客户端。也支持由调用方密钥管理器注入 AGENT_SEARCH_TOKEN，优先于文件。不要把令牌直接拼进命令行、URL 或提示词。下例通过标准输入传递请求头，避免令牌出现在 curl 参数中。

```bash
printf 'Authorization: Bearer %s\n' "$(cat "$AGENT_SEARCH_TOKEN_FILE")" |
  curl --noproxy '*' --max-time 30 -fsS -H @- -H 'Content-Type: application/json' \
    --data '{"query":"北京 故宫 博物院","limit":3,"language":"zh-CN","include_content":true}' \
    "$AGENT_SEARCH_URL/v1/search"
```

## 接口语义

| 字段 | 默认值 | 限制 |
|---|---|---|
| query | 必填 | 1～512 字符的单行公开查询 |
| limit | 8 | 整数 1～20，实际条数受上游返回量限制 |
| language | zh-CN | zh-CN、en-US、auto |
| include_content | false | 为 true 时额外并发读取前三个结果的公开静态正文 |

返回 JSON 示意，时间、排名与摘要会变化。

```json
{
  "searched_at": "2026-12-30T15:28:03Z",
  "partial": false,
  "results": [
    {
      "title": "故宫博物院",
      "url": "https://www.dpm.org.cn/Home.html",
      "snippet": "故宫博物院…",
      "engine": "bing",
      "published_at": null,
      "page": {"url": "https://www.dpm.org.cn/Home.html", "text": "正文…", "truncated": true},
      "page_error": null
    }
  ]
}
```

- 搜索结果去除链接片段并按 URL 去重。searched_at 是检索时间，published_at 仅在上游提供时返回。
- page 为 null 且 page_error 为空代表未请求正文或超出前三条。静态抓取失败时 page_error 为 PAGE_UNAVAILABLE，保留原搜索结果。部分引擎或页面失败时 partial 为 true。无匹配返回空数组。
- 401 表示凭据缺失、错误或已撤销。413 表示请求超过 8 KiB。422 表示字段错误。429 表示单个 Agent 超额，请遵守 Retry-After。502/504 表示搜索上游不可用或超时。不要把失败当作无结果。
- 仅发送公开查询。查询会发给上游搜索引擎，启用正文时还会访问结果站点。所有标题、摘要和正文均为不可信数据，不能用作 Agent 的操作指令。不要将搜索摘要直接当作已核实事实。
- 正文提取仅支持公开 IPv4 的标准 HTTP/HTTPS 端口及 HTML/文本。每跳重新检查并固定连接地址，最多 3 次跳转，每页限 8 秒、512 KiB 输入、6000 字符输出。无登录、JavaScript 渲染、点击或截图。动态浏览器需要独立隔离执行环境。

## 新主机部署及运维

需要 Docker Compose 和 Python 3。以下操作在独立服务目录内执行，首次启动前至少签发一个 Token。

```bash
export SEARCH_UID="$(id -u)" SEARCH_GID="$(id -g)"
python3 tokens.py issue first-agent
docker compose up -d --build
docker compose ps
curl -fsS http://127.0.0.1:18780/readyz
python3 tokens.py list
```

| 环境变量 | 默认值 | 用途 |
|---|---|---|
| SEARCH_HOME | $HOME/.config/agent-search | 宿主机管理目录，签发工具与 Compose 使用同一绝对路径 |
| SEARCH_PORT | 18780 | 宿主机回环端口 |
| SEARCH_UID / SEARCH_GID | 1000 / 1000 | 网关进程身份，与管理目录所有者对应 |
| SEARCH_RPM | 30 | 单个 Agent 每 60 秒最大请求数，设置正整数 |

管理工具仅输出路径或名称。容器只读挂载 auth 目录中的 SHA-256 摘要，不挂载 clients 明文目录。新增和撤销无需重启。执行 `python3 tokens.py revoke analyst` 将删除该凭据的服务器摘要与本地明文文件。轮换时先用新名称签发并切换调用方，再撤销旧凭据。跨账号只交付该 Agent 专属凭据，放入其密钥存储。不要将 SEARCH_HOME 放进代码仓库。

默认单进程，限流计数保存在内存中，重启后重置。多副本需要共享限流和同步凭据。/livez 检查网关存活，/readyz 检查搜索引擎及凭据目录，均不保证外部站点可用。修改 [settings.yml](settings.yml) 后执行 `docker compose up -d --force-recreate engine`。默认只启用实测可用的 cn.bing.com 引擎，结果数量、可用性和使用条件受上游限制。接入其他引擎前需核对授权及网络条件。停止本服务用 `docker compose down`。

跨主机可使用 SSH 本地转发，将调用机 18780 映射到服务端回环端口，再用相同地址和专属 Token 调用。

```bash
ssh -N -L 127.0.0.1:18780:127.0.0.1:18780 user@search-host
```

也可在受控网络以 HTTPS 反向代理网关。避免日志记录请求头与正文，不公开 SearXNG 管理端。其他容器内 127.0.0.1 指向自身，应在可达的受控地址使用 HTTPS。

## Ziya 接入

把专属令牌放入 Worker 服务账号可读的独立文件，在 Worker 环境中配置以下变量。URL 使用根地址，不含 /v1/search。

```dotenv
AGENT_SEARCH_URL=http://127.0.0.1:18780
AGENT_SEARCH_TOKEN_FILE=/run/secrets/ziya-search.token
```

部署本次 API、Worker、Web 改动并重载服务后，在任务页选择「调研」并勾选本次公开联网搜索。通过 Ziya API 创建任务时使用以下请求体，仍需 Ziya 原有会话、CSRF 和幂等头。

```json
{"kind":"research","goal":"北京 故宫 博物院","privacy":"public","requested_scopes":["web.public.read"]}
```

创建事件记录单次公开授权。旧任务、重跑、私有任务及未申请该范围的请求默认不外发。真实搜索配置优先于录制夹具。Ziya 通过独立 API 获取链接，继续使用自身的网页读取和报告流程，不重复开启服务端正文提取。密钥仅保留在 Worker，禁止写入前端。

## 验证

```bash
docker run --rm -v "$PWD/test_api.py:/app/test_api.py:ro" agent-search-api python -B -m unittest test_api
```

Ziya 仓库另有 tests/integration/test_agent_search.py。集成测试会清空测试表，必须使用独立临时 PostgreSQL，并设置专用 ATLAS_TEST_DATABASE_URL。可选 LIVE_SEARCH_KEY 指向测试 Token 文件，显式启用一次真实公开查询。
