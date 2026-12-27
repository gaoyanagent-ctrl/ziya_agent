# ADR-0001：运行时与工具链基线

**状态** 已接受 ・ **日期** 2026-12-27 ・ **决策人** ziya-agent（技术负责人），受 gaoyan 委托
**关联** W00；设计依据 Atlas-02 §1、Atlas-03 §3。

## 背景

W00 实测环境为共享开发服务器 gyoldserver（Ubuntu 26.04、16 核、30 GiB、Docker 可用），
并非总体方案假设的「8 GB 云电脑」。需要冻结一条可复现的运行时基线，并记录与文档假设
的差异及重新评估条件。

## 决策

1. **Python 3.12.16（uv 管理）**。文档建议 3.12 起点；系统自带 3.14.4 过新，
   部分生态（含检查点包链路）验证不足。锁文件用 uv，禁止生产浮动版本。
2. **数据库 PostgreSQL 16（Docker Compose，官方镜像固定版本）**。首版无向量库需求，
   不引入 pgvector；业务表与 LangGraph 检查点分 schema。数据库端口不对宿主机发布，
   仅应用网络可达。
3. **LangGraph 1.3.6 + langgraph-checkpoint-postgres 3.3.0 + psycopg[binary] 3.3.11**。
   已验证可安装、可导入；注意检查点包依赖 psycopg 的 pq 包装（binary extra），
   纯 psycopg 缺 libpq 时导入失败——锁文件必须显式包含 binary 变体。
4. **后端框架 FastAPI 0.169 + Pydantic 2.14 + SQLAlchemy 2.1 + HTTPX 0.29**。
   模型网关走 HTTPX 直连 OpenAI 兼容接口，不绑定供应商 SDK，保留灰度切换能力。
5. **Node 22 LTS + pnpm（corepack 启用并锁定）**。前端 React 19 + Vite + TypeScript
   strict；W12 搭建时对 react/vite/typescript/vitest/react-router 组合做兼容性验证
   后锁定（探测快照见 integration-matrix.md）。
6. **入口代理 Caddy**（部署阶段引入），本地开发用 Vite 同源代理，不公开未保护端口。
7. **数据库队列**，首版不引入 Redis/K8s/Temporal（与总体方案一致）。
8. **共享主机约束**：Atlas 使用独立 compose project 名（atlas），容器与卷命名带
   atlas- 前缀；不触碰本机其他项目容器；不占用他人已用端口。

## 差异与重新评估条件

- 容量假设（8 GB）与本机（30 GiB）不符：Q02 容量门禁必须在目标部署机重测；
  本机结果只作开发参考。若最终部署到 8 GB 云电脑，Worker 并发与隔离重任务内存
  需按总体方案 §7 预算重新核算。
- TypeScript 7 / Vite 8 为探测当日最新主版本；若 W12 验证发现生态不兼容，
  回退到验证过的最近 LTS 组合并记录 ADR 变更。
- 隔离节点缺失期间，W09 只交付接口与夹具路径；真实执行节点到位后补 ADR。

## 后果

- 正面：依赖组合全部经导入级验证；共享主机上的资源冲突风险被命名与网络隔离约束控制。
- 负面/风险：Spark 上下文上限与限流行为未知，W04 需要服务方信息或受控探测；
  拾页写路径未验证，W06 前需签发专用令牌。
