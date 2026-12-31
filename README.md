# Atlas（ziya）个人 AI Agent

面向个人使用者的贾维斯式助理：手机提交任务，断线后继续运行；敏感动作逐项审批；
成果、引用、测试记录与费用可回溯。

- 总体方案：[docs/Atlas-01-总体方案.md](docs/Atlas-01-总体方案.md)
- 详细设计：[docs/Atlas-02-详细设计.md](docs/Atlas-02-详细设计.md)
- 开发计划与验收：[docs/Atlas-03-开发计划与验收.md](docs/Atlas-03-开发计划与验收.md)
- 项目进度：[docs/progress.md](docs/progress.md)
- 问题清单：[docs/issues.md](docs/issues.md)
- 环境基线（W00）：[docs/environment.md](docs/environment.md)

## 仓库结构

| 目录 | 内容 |
|---|---|
| `apps/api`、`apps/worker`、`apps/scheduler` | 三种 Python 入口进程 |
| `apps/web` | React + TypeScript PWA |
| `atlas/domain`、`atlas/application`、`atlas/ports`、`atlas/graphs`、`atlas/adapters` | 领域层、应用层、端口、工作流、适配器 |
| `packages/contracts` | 前后端共享契约与生成类型 |
| `skills`、`evals`、`tests`、`deploy` | 技能、评测集、测试、部署 |
| `docs` | 设计基线、ADR、进度与验收记录 |

## 约定

- 真实凭据只经密钥文件引用注入，禁止提交仓库。
- 未真实联调的功能保持功能开关关闭并标记「待验收」。
- 每个工单独立分支 `feat/Wxx-模块`，提交引用工单号。

## 独立联网搜索

[Agent Search 部署及接入说明](services/agent-search/README.md) 包含独立 Docker Compose 服务、每个 Agent 的 Token 管理、HTTP 接口和 Ziya 公开调研授权方式。

## 独立沙箱与公网接入

- [Agent Sandbox 部署及接入说明](services/agent-sandbox/README.md) 覆盖一次性 KVM 虚拟机、Python / Node.js、异步任务和文件回收。
- [两个服务的域名、Token 管理与运维](services/edge/README.md) 适用于 Ziya 及其他 HTTP 客户端。
