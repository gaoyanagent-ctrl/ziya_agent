# naturedao.tech · 两个 Agent 服务入口

两个服务使用独立 HTTPS 源和独立凭据。DNS 指向现有公网 Nginx。共享一张涵盖两个子域的 Let's Encrypt SAN 证书，不共享 Token。不要将代码产物作为同源 HTML 托管在这两个域名下。

| 公网地址 | 服务端回环端口 | 调用契约 | 接入文档 |
|---|---|---|---|
| https://search.naturedao.tech | 18780 | POST /v1/search | [Agent Search](../agent-search/README.md) |
| https://sandbox.naturedao.tech | 18781 | POST /v1/run、POST /v1/jobs | [Agent Sandbox](../agent-sandbox/README.md) |

公网 Nginx 经 SSH 反向端口转发到运行服务的本机。容器只发布回环端口。SSH 配置为用户级 systemd 服务 [agent-edge.service](agent-edge.service)，运行账号已启用 linger。专属隧道私钥在该账号的 ~/.config/agent-edge/tunnel，远端 authorized_keys 对应的 agent-edge-naturedao 条目禁止 shell、限制转发地址。不要复制个人登录密钥给 Agent。

## 为新 Agent 配置凭据

在服务宿主机，从本目录执行。两个命令只返回文件位置。

```bash
python3 ../agent-search/tokens.py issue analyst
python3 ../agent-sandbox/tokens.py issue analyst
```

将相应文件通过密钥存储交给调用方。无需两个服务的 Agent 只签发所需服务的 Token。配置支持以下变量，两个 Python 示例客户端也支持带 _FILE 后缀的 Token 文件变量。

```dotenv
AGENT_SEARCH_URL=https://search.naturedao.tech
AGENT_SEARCH_TOKEN=<搜索专属令牌>
AGENT_SANDBOX_URL=https://sandbox.naturedao.tech
AGENT_SANDBOX_TOKEN=<沙箱专属令牌>
```

单独失效使用各自的 `tokens.py revoke analyst`。撤销阻止后续请求，已在执行的任务如需中止，应先取消再撤销。

## 维护

- 本机检查 `systemctl --user status agent-edge`、`journalctl --user -u agent-edge` 及两个服务目录下的 `docker compose ps`。隧道断开时两站可能同时返回 502。
- Nginx 独立站点 /etc/nginx/sites-available/agent-tools 由 [acme.conf](acme.conf) 和 [https.conf](https.conf) 顺序拼接，sites-enabled 中为软链接。改动后先执行 nginx -t，再 reload。HTTP 端口仅提供 ACME challenge，业务请求直接用 HTTPS。
- Certbot 使用 webroot /var/www/html，证书名 search.naturedao.tech，续期由服务器现有 certbot.timer 和 reload-nginx.sh 处理。变更域名时同步修改证书 SAN 和 Nginx 白名单。
- 两站 /livez、/readyz、/docs 和 /openapi.json 无需 Token。业务请求带 Authorization: Bearer。不要在请求路径、查询字符串、日志和 Git 中保存 Token。
- 若需下线两个入口，先在公网服务器停用 agent-tools 站点并测试、重载 Nginx，再在本机执行 systemctl --user disable --now agent-edge，删除远端仅属于 agent-edge-naturedao 的公钥条目。不要移除其他站点、登录公钥或共享的续期任务。

## 统一管理后台

[管理后台部署说明](../agent-admin/README.md)。在 Docker 主机启用用户服务 agent-admin-edge.service，将本地 18782 转发至边缘服务器回环端口 18782。为 agents.naturedao.tech 配置 DNS，在边缘服务器先加载 admin-acme.conf，再通过 certbot 的 webroot 模式使用 /var/www/html 签发证书。将 admin-https.conf 追加至同一站点，执行 nginx -t 后重新加载 Nginx。
