# Atlas（ziya）运行手册（W13 / M13）

- **适用**：S5 发布与日常运维；恢复目标 RPO ≤ 24 小时、RTO ≤ 4 小时（Q05/AT13）。
- **部署单元**：proxy（Caddy，deploy/Caddyfile）、api（systemd
  deploy/systemd/atlas-api.service）、worker（atlas-worker.service，常驻循环）、
  scheduler（atlas-scheduler.service，15 秒扫描）、postgres（容器
  atlas-postgres，deploy/docker-compose.yml；atlas-postgres.service 托管启停）。

## 1. 部署与回滚

1. 拉取代码 → `uv sync --frozen` → `alembic upgrade head`（先扩展后收缩；
   不可逆变更前先 `scripts/backup_w13.py` 快照）。
2. `make ci` 本地全绿后再切换 systemd 单元；回滚 = 切回上一版本 tag +
   alembic 收缩迁移（如有）+ 重启单元。
3. 前端：`cd apps/web && npm ci && npm run build`，产物由 Caddy 托管。

## 2. 备份（每日，异机加密由主机层 cron + restic 等承担）

```bash
uv run python scripts/backup_w13.py --out-dir /var/backups/atlas \\
    --db atlas --artifact-root /var/lib/atlas/artifacts
```

产物：`backup-<时间戳>.dump`（pg_dump -Fc）+ `manifest-<时间戳>.json`
（文件 SHA-256 清单、关键表行数、时间戳）。保留策略：7 日备 + 4 周备。
备份期间冻结清理由维护窗口保证。

## 3. 恢复演练（每月；AT13 口径）

```bash
uv run python scripts/restore_drill.py --backup-dir /var/backups/atlas \\
    --target-db atlas_drill --cleanup
```

步骤：空库 → pg_restore → 行数/哈希核验 → **撤销全部旧会话** → 报告。
恢复环境**零真实外发**（脚本不触达外部服务；通知/外发在恢复后人工复核
再开放流量）。恢复后先核对 DISPATCHED / UNKNOWN / 运行中任务。

## 4. 监控与指标

```bash
DATABASE_URL=... uv run python scripts/metrics_w13.py   # 队列深度/状态分布/通知失败/审批积压
```

- JSON 日志（trace_id 中间件）：`journalctl -u atlas-api -o cat`，按
  trace_id 串联单请求全链路（定位失败的标准路径）。
- 预算告警：通知 FAILED 积压 > 0、QUEUED 深度持续增长、p95 > 500ms 时人工介入。
- 压测基线：`scripts/loadtest_w13.py`（本地共享机基线 p95 9.9ms、零错误；
  目标云电脑需按 Q02 复测，见问题清单）。

## 5. 模型回归（费用门控）

真实 Spark 契约测试以 `ATLAS_SPARK_CONTRACT=1` 门控（CI 无密钥自动跳过）：

```bash
ATLAS_SPARK_CONTRACT=1 uv run pytest tests/unit/test_model_providers_contract.py -m contract
```

未授权禁止真实收费调用；回归结果记入验收记录。

## 6. 事故响应（摘要）

1. P0/P1：停止派发 → 保留现场（日志/trace_id）→ 升级用户。
2. 数据损坏：按 §3 恢复演练流程恢复最近备份，核对清单哈希与任务状态。
3. 安全事件：吊销全部会话（sessions.revoked_at）→ 轮换令牌（含拾页 MCP
   令牌）→ 审查审计表 app.audit。

## 诚实标记

- systemd 单元为目标机模板，未在真实 systemd 主机演练（当前经 frp +
  uvicorn 直跑）；异机加密备份由主机层工具承担，本仓库交付库内备份与
  恢复演练脚本；Q02 容量门禁需目标云电脑复测。
