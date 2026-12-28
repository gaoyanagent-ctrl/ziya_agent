# ADR-0009 · W09 沙箱隔离执行技术决策

- **状态** 已采纳（2026-12-28）
- **范围** M09 开发与沙箱（W09）；消费 §M09 冻结的端口协议（submit/status/cancel/collect）与
  W03 持久化执行、W10 成果存储；影响 W08（浏览器隔离节点）、W14（学习练习沙箱）、
  E04（原型旅程）的接入方式
- **依据** Atlas-02 §M09，Atlas-03 W09 工单与 AT09 用例，W00 隔离节点缺口（issue #6）

## 决策

1. **隔离基线与诚实拒绝**：普通容器不构成对不可信代码的充分隔离（§M09 冻结）。
   Docker 执行器仅用于已审核夹具（fixtures/sandbox/，源码入库可审阅、版本经 Git 固定）；
   build 功能开关默认关闭；无合格执行节点时 UnavailableSandboxExecutor 诚实拒绝
   （SANDBOX_UNAVAILABLE），绝不降级到不受隔离的执行路径。真实独立隔离节点到位后
   接入同一端口（issue #6 跟踪）。
2. **资源限额冻结**：1 vCPU、1024MB 内存、128 pids、1024MB /tmp（tmpfs）、
   单阶段 120s 超时、单路输出 1MiB 上限；执行器提交前再校验配额（违规 → ValueError →
   作业 FAILED）。限额由领域对象 SandboxQuota 冻结并支持 validate()。
3. **网络与文件系统隔离**：--network=none 默认断网（net-probe 夹具验证 NETWORK_BLOCKED）；
   --cap-drop=ALL + --security-opt=no-new-privileges；输入只读挂载（/work:ro）、
   状态卷读写挂载（/state）；宿主用户目录与仓库路径对容器不可见（path-probe 夹具验证
   PATH_ISOLATED）。容器以 --cap-drop=ALL 运行后 root 无 DAC_OVERRIDE，状态目录在宿主侧
   置 0777（临时工作区，作业结束整体销毁，无持久暴露面）。
4. **工作区模型**：同一构建作业的所有阶段与修复轮次共享以 job_id 为键的工作区
   （输入幂等覆写、状态卷跨阶段与轮次保留——flaky-demo 依赖此完成「首轮失败 → 二轮成功」）；
   作业终结（成功/失败/取消/超时/不可用）后 BuildService 经 finally 统一调用
   destroy_workspace，保证无残留（WORKSPACE_DESTROYED 销毁记录）。
5. **阶段协议与状态机**：SUBMITTED → PREPARING → RUNNING → TESTING →（测试失败且轮次未尽
   REPAIRING → RUNNING…）→ SUCCEEDED / FAILED / TIMED_OUT / CANCELLED / SANDBOX_UNAVAILABLE；
   valid_transition 冻结状态机（非法迁移抛 InvalidBuildTransitionError）；修复上限两轮
   （MAX_REPAIR_ROUNDS=2），超限 FAILED 且保留失败记录（diagnostics + 测试报告）。
   超时/取消由执行器 kill 进程树（docker kill）并销毁临时环境，记录 TIMEOUT_KILL /
   CANCEL_KILL；采集即销毁（collect 后容器必须不存在）。
6. **依赖准备**：首版夹具仅允许标准库（dependencies 非空 → DEPENDENCY_PREPARATION_UNAVAILABLE
   诚实拒绝，执行器零触达）；批准源 + 锁文件的独立受限准备阶段随生成项目落地（issue 跟踪）。
7. **验证语义**：运行阶段以退出码为准；测试阶段使用预置测试（unittest discover，
   tests/__init__.py 保证只读挂载下可导入）；成果采集为源码清单 + 测试报告（unittest -v
   输出走 stderr，报告合并 stdout/stderr 两路）+ 运行说明，经 artifact_sink 入库（E04 接线
   LocalObjectStore + ArtifactRepository）。
8. **模型驱动修复与图挂接**：模型驱动的自动代码修复随 E04 旅程接入；build 子图
   （LangGraph）挂接与 Worker 消费随图编排工单落地（issue #22 系列）。W09 交付应用层
   BuildService（编排、状态机、销毁纪律）与执行端全套，不私藏审批/策略副本。

## 后果

- 正面：夹具级 build 全流程（运行/测试/修复/超时/断网/路径隔离/销毁）真实 Docker 验证；
  状态机与销毁纪律有单元 + 集成双层守卫；诚实拒绝路径可审计。
- 代价/待办：真实隔离节点（#6）、依赖准备阶段、模型驱动修复（E04）、build 子图挂接
  均如实标记未落地，登记 issues.md；网页测试联调随 W08 浏览器适配器（W09b）。
