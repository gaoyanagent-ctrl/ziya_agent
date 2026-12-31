# Agent 服务管理后台

登录 [管理后台](https://agents.naturedao.tech)，账号为 `admin`。在运行 Docker 的主机上以部署用户读取 `~/.config/agent-admin/password`，请转存到密码管理器。容器仅读取 verifier。

## 日常操作

- 在「搜索配置」中选择 Tavily，填写 `https://api.tavily.com` 和 API Key，先测试连接，再保存。测试会向供应商发起一次真实查询，可能消耗额度。自定义 HTTPS 地址时需重新输入 Key。可开启故障回退，届时查询可能发往 SearXNG。手动选回 SearXNG 并保存即可切回。
- 搜索和沙箱分别签发 Token。新值只展示一次，客户端通过 `Authorization: Bearer <Token>` 使用。轮换和撤销立即使旧值失效。后台不会更新 CLI 留在 clients 目录中的明文副本，请同步更新调用方并清理失效文件。
- 调用统计从启用时起按北京时间汇总。搜索按已鉴权请求计数，沙箱按结束任务计数。统计包括测试流量，不保存查询内容、代码或 Token。

## 部署与恢复

使用默认配置目录，在两个服务首次启动前运行 `python3 setup.py`。按各自 README 启动搜索和沙箱后，在本目录运行 `docker compose up -d --build`。确保 ADMIN_UID 和 ADMIN_GID 对应部署用户，默认均为 1000。公网配置见 [边缘代理](../edge/README.md)。

重置密码后需要重新挂载 verifier。在本目录执行以下命令。

```sh
python3 setup.py --reset
docker compose up -d --force-recreate --no-build
curl -fsS https://agents.naturedao.tech/livez
```

分别安全备份 `~/.config/agent-search/provider/config.json` 和 `~/.config/agent-search/provider.key`。前者在保存配置后生成，恢复原密钥才能解密已保存的 Tavily Key。恢复挂载的密钥文件后重建搜索和后台容器。
