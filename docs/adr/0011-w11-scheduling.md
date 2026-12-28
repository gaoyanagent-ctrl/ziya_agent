# ADR-0011 · W11 调度与通知技术决策

- **状态** 已采纳（2026-12-28）
- **范围** M11 调度与通知（W11）；消费 W02 任务契约（幂等键/事件 seq）与 §6 API
  纪律（CSRF/幂等）；影响 W08（调研任务定时化）、W14（学习提醒）、W12（消息中心
  UI）、W15（E01 晨报旅程）的消费方式
- **依据** Atlas-02 §M11/§5（schedules/triggers/notifications/outbox 表），
  Atlas-03 W11 工单与 AT11 用例（上海 07:00、双调度器竞争、停机两天、重复上传、
  渠道故障、补测夏令时）

## 决策

1. **触发唯一性是正确性保证，行锁是并发收敛第一道**：app.triggers 上
   (source_id, fire_key) 唯一约束保证「每个触发键至多一个任务」；lock_due 使用
   FOR UPDATE SKIP LOCKED，双调度器竞争时同一行只被一个调度器处理。竞争兜底：
   后到者触发插入冲突 → 不创建第二个任务，仅推进 next_at。
2. **事务纪律（对 §M11「同一事务」的实现口径）**：触发记录插入与任务创建复用
   TaskService 的提交纪律——触发记录先 flush（未提交），create_task 末尾的
   commit 将触发、任务、运行、事件、幂等记录一并提交；next_at 推进为紧随的
   独立提交。若两次提交之间崩溃：触发已存在而 next_at 未推进，下一轮 tick
   触发插入冲突 → 走 duplicate 分支仅推进 next_at——不变量「每个触发键恰好
   一个任务」由唯一约束闭合，不依赖跨提交的事务原子性。任务创建异常时整体
   回滚（触发记录随事务丢弃），下一轮重试；模板在创建/更新时已校验
   （kind ∈ 任务契约、goal 长度），持续性失败概率受控。
3. **补跑语义冻结**：catchup_latest（默认）——欠账超过 24 小时窗口（CATCHUP_WINDOW）
   → 记一条 skipped_out_of_window 触发（不建任务）并推进到未来时刻；窗口内
   → 只补最近一次（fire_key 取最后一个欠账时刻的本地时间），中间欠账被推进
   消费不产生任务。skip 策略——迟到超过两个扫描周期（30 秒）即记跳过。
   暂停（enabled=false）的计划不触发不补跑；恢复启用时从恢复时刻重算 next_at。
4. **夏令时纪律**：next_occurrences / missed_occurrences 以「本地化 → UTC →
   转回本地」往返校验识别 DST 缺失时间并跳过；秋季回拨的重复本地时刻只返回
   fold=0 首次，fire_key 按本地时刻生成——两个 UTC 瞬间同键，唯一约束保证
   仅触发一次。cron 一律五字段 + IANA 时区存储，next_at 一律 UTC。
5. **通知与业务彻底解耦**：任务生命周期（完成/待批/失败/核查）→ 站内消息，
   event_id = task_id:最新seq:kind，唯一约束幂等（重复同步不重复；seq 变化
   视为新的生命周期事件）。同步只读任务、只写消息，绝不修改任务状态。
   外部推送为可选能力（PushChannelPort）：未配置渠道时诚实标记不可达
   （通知保持 FAILED 并按 60 秒基数、2 倍递增、上限 3600 秒退避重试），
   绝不以模拟渠道冒充送达；重试只重发消息，禁止重跑业务任务。
6. **上传事件来源冻结**：确认上传（confirm-upload）为首版唯一文件事件来源，
   source_id + event_id 去重（upload_fire_key），不监视宿主目录。
   SchedulerService.handle_upload_event 已交付并经集成验证；与 W10
   POST /api/v1/uploads 的挂钩属后续文件事件源工单（如实标记，见 issues）。
7. **调度入口与可注入时钟**：apps/scheduler/worker.py 每 15 秒
   （SCAN_INTERVAL_SECONDS）一轮：tick 触发 + 任务事件消息同步 + 通知独立
   重试；--once 单轮模式适配 cron/systemd 定时器。Clock 协议可注入
   （FixedClock 测试、SystemClock 运行）；验收以测试直接调用 tick()/run_once()
   为准，常驻进程系统级部署（开机自启/监控告警）不在 W11 验收范围。
8. **晨报模板与契约边界**：MORNING_REPORT_TEMPLATE 冻结——0 7 * * *
   Asia/Shanghai、kind=research、goal 覆盖昨日完成/待办与日程/待审批/知识更新
   四节；sections 为前端渲染元数据不进入任务契约。任务 kind 契约（chat/
   research/knowledge/build/learn）不在 W11 扩展；创建计划缺省套用晨报模板。
   校验错误口径与 API 一致：CRON_INVALID / TIMEZONE_INVALID → 422。

## 后果

- 正面：双调度器/重复事件/崩溃恢复在数据库约束层面闭合，「每个触发键恰好
  一个任务」可审计；通知失败与业务执行完全隔离；DST 行为有单元测试与
  集成测试双层锁定。
- 代价与风险：tick 为单点扫描（个人助理规模可接受；worker 失联时计划停摆，
  恢复后按补跑语义收敛）；通知同步每轮扫描 50 条上限，极端积压下旧任务可能
  延迟通知（updated_at 新者优先）；外部推送渠道适配器未实现（可选能力，
  机制经测试替身验证）；worker 常驻部署单元与监控待运维阶段落地。
- 迁移：0009_w11_scheduling（schedules/triggers/notifications/outbox，
  app schema）；契约快照与前端类型已再生成（新增 4 个端点）。
