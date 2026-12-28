# W13 验收记录 · CI 起步阶段（S1 子集）

- **工单 / 模块 / 验收**：W13 / M13 运维与评测（CI 起步子集）/ AT13 前置部分
- **版本 / 提交**：feat/W13-ci-start 分支（2026-12-28），合并提交见 git 历史
- **环境**：gyoldserver 共享开发机；uv + CPython 3.12.16；Node v22.22.1 / npm 9.2.0；
  PostgreSQL 容器 atlas-postgres（127.0.0.1:5440）；GitHub 远端仓库 gaoyanagent-ctrl/ziya_agent
- **范围说明**：W13 贯穿 S1–S5。本记录仅覆盖 S1 的「CI 起步」：流水线序列、空库迁移测试、
  前端门禁纳入。故障演练、追踪、预算告警、异机备份、恢复、压测与模型回归随 W13 汇总阶段（S5）；
  AT13 完整操作（禁出口恢复演练、模型故障 trace 定位）不在本阶段。
- **通过条件**（Atlas-03 §7 PR 顺序）：锁文件复现 → 静态检查与密钥扫描 → 单元测试 →
  空库迁移和升级测试 → 契约差异检查 → 模拟端到端测试，全部可在本地与 CI 复现。

## 验收记录

| 版本 / 提交 | 环境 / 设备 | 用例 | 预期与实测 | 证据引用 | 结论 | 缺陷 / 复测人 |
|---|---|---|---|---|---|---|
| feat/W13-ci-start | 真实 PostgreSQL 隔离空库 | 空库从零 upgrade head | 预期：0001–0003 全部业务表（11 张）建立，版本号等于 head；实测：一致 | tests/integration/test_migrations.py::test_upgrade_head_from_empty_database | 真实通过 | 无 |
| 同上 | 同上 | 重复 upgrade head 幂等 | 预期：无错误，版本号不变；实测：一致 | test_migrations.py::test_upgrade_head_is_idempotent | 真实通过 | 无 |
| 同上 | 同上 | 删库重建可复现 | 预期：删除后重建仍能从零升级；实测：一致 | test_migrations.py::test_migration_drops_clean | 真实通过 | 无 |
| 同上 | 本地完整序列 | make ci（重排后） | 预期：密钥扫描→lint→mypy→单元 157→迁移 3→集成 40（37+3）→契约→web 类型/测试 9/9→构建 全绿；实测：一致 | docs/acceptance/evidence/2026-12-28-W13-ci-start.log | 真实通过 | 无 |
| 同上 | GitHub Actions（runner ubuntu-latest） | ci.yml 流水线运行 | 预期：与本地序列一致；实测：首次运行（98c376f）失败于 npm ci ERESOLVE，修复冗余依赖后第二次运行（4262312）全部步骤 success（约 73 秒）；uv.lock 清华镜像在 runner 侧可达 | docs/acceptance/evidence/2026-12-28-W13-ci-start.log（运行号 52221127946 / 52221513525） | 真实通过（含一次失败与修复记录） | 无 |
| 同上 | — | 真实浏览器 E2E（test-e2e）、评测（eval-offline）、预发冒烟（smoke-staging）、备份校验（backup-verify） | 预期：— | — | 未落地：Makefile 如实保持退出非零；分别随 W12 完整、W13/Q06、W13 汇总阶段 | 无 |

## 回归与门禁

- make ci 全绿（新序列含 secret-scan 前置与 test-migration、web-* 门禁）；
  web-typecheck/web-test/web-build 带 node_modules 守卫，缺失时自动 web-install。
- 未跟踪文件密钥补扫：无命中（task-* 子串误报已人工排除）。
- 过程中修复：ruff 子集比较写法（EXPECTED_TABLES <= app_tables → app_tables >= EXPECTED_TABLES，--fix）；
  GH Actions 首次运行 npm ci ERESOLVE——openapi-typescript@7.13 对等依赖要求 typescript ^5.x，
  与项目 TS 7.1.2 冲突；该工具仅由 gen-types.sh 隔离安装，移除 apps/web 冗余 devDependency 后通过
  （fix/W13-ci-npm-peer，无需 legacy-peer-deps）。

## 结论

**W13 CI 起步阶段验收通过（代码级）**：Atlas-03 §7 的 PR 检查顺序已在 make ci 固化，
空库迁移与升级测试 3 项真实通过，前端门禁纳入统一序列；GitHub Actions 工作流已入库，
经一次失败与修复后于 runner 全步骤通过（真实通过，证据见回归日志）。AT13 完整验收与
S5 汇总项不在本阶段范围。
无 P0/P1/P2 缺陷；无安全要求降级（CI 默认不访问私人服务，密钥扫描前置）。

## 复测人

CI 首次运行与 S5 汇总项复测随 W13 后续阶段；当前由 AI 受托执行并留证据。
