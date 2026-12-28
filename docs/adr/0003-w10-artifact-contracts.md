# ADR-0003 · W10 项目与成果契约冻结决策

- **状态** 已采纳（2026-12-28）
- **范围** M10 项目与成果（W10）；影响 W06（sources 消费）、W12（上传/下载 UI）、W13（容量与备份）、W15（归档）的消费方式
- **依据** Atlas-02 §4 M10/§5/§6，Atlas-03 W10 工单，ADR-0002 第 3/5 条

## 决策

1. **object_key 服务端生成**：uuid4 十六进制 32 位，白名单正则采用
   ^[0-9a-f]{32}\Z（用 \Z 而非 $：Python 正则的 $ 会放行末尾换行符，安全边界）。
   文件名仅作展示与下载附件名，校验拒绝：空名、超 255 字符、控制字符、
   路径分隔符（/ 与 \）、点路径段（. 与 ..）。符号链接与根目录逃逸在存储
   适配器二次防御（解析后必须仍位于卷根内）。
2. **上传流水线**：大小检查（>25 MiB → 413 UPLOAD_TOO_LARGE）→ 文件名校验
   （非法 → 422）→ 项目归属核验 → 幂等读取 → 临时文件 + SHA-256 → 原子移动
   → 登记清单 → 幂等写入 → 提交。路由只读取到上限+1 字节即判定超限。
3. **上传幂等**：route 为 POST /uploads，请求摘要含内容 SHA-256；
   缺 Idempotency-Key → 400（与 ADR-0002 第 10 条一致）。并发竞争败者回滚后
   重放胜者结果；其已原子移动的文件成为孤立文件，由回收作业清理（第 7 条）。
4. **artifacts.task_id 为可空文本而非外键**：空值表示用户直接上传（无任务上下文）；
   任务产物由 W07/W03 写入。sources 表随本迁移建立（Atlas-02 §5），
   消费方为 W06 知识联调，本工单不实现读写端点。
5. **下载**：按 artifact_id + owner 范围鉴权；响应为附件（Content-Disposition
   attachment，文件名走 RFC 5987）、Cache-Control: no-store、X-Content-Type-Options:
   nosniff。object_key、卷路径、owner_id 一律不出现在响应与导出清单中。
   已登记但文件缺失 → 500 ARTIFACT_FILE_MISSING（不泄露内部键）。
6. **导出**：GET /projects/{id}/export（只读计算，无副作用，故不要求
   Idempotency-Key）。导出前逐文件重算 SHA-256 与登记值比对，不一致 →
   500 EXPORT_HASH_MISMATCH。清单 schema_version=1，只含展示名、摘要、
   元数据与计数；密钥、运行令牌、浏览器会话天然不在数据面内。
7. **孤立文件回收**：apps/worker/orphan_reclaim.py，默认宽限期 3600 秒。
   只删除「未登记且超过宽限期」的正式文件与临时目录残留；已登记文件
   永不被该作业触碰（AT10：清理不损坏已登记文件）。定时调度与告警随 W13。
8. **项目 API**：POST /projects 为副作用 POST，必须 Idempotency-Key；
   (owner_id, name) 唯一约束按 ADR-0002 第 3 条预留、本工单落地
   （uq_projects_owner_name），重名 → 409 PROJECT_NAME_EXISTS。
   ensure_default 改为保存点插入 + 冲突重读：新索引暴露的并发竞态已修复
   （集成测试 test_at02_concurrent_same_key 复验通过）。
9. **项目进度摘要**：progress 含 artifact_count 与 task_count；
   项目完整内容面（README、需求、关键决策、源码版本、测试记录、续接点）
   与消息中心分别随 W11（消息 API）与 W15（归档/课程）扩展，本工单不实现。
10. **成果清单暂无分页**：返回 items + next_cursor: null；如数量增长需要，
    随 W13/W15 补 keyset 分页（与任务列表同构）。
11. **存储适配器**：本地文件卷（Settings.artifact_root / ARTIFACT_ROOT；
    Compose 独立命名卷 atlas-artifacts）。async 签名下为阻塞 IO（本地卷
    场景可接受）；线程化、容量规划与压测随 W13。分片上传不在本工单范围
    （单文件 25 MiB 上限满足 R10 首版）。

## 后果

- 正面：上传/下载/导出/回收全链路在真实 PostgreSQL 与真实文件卷上验证；
  幂等、越权、路径穿越、超限均有测试与契约守卫；唯一约束补齐数据边界。
- 代价：ensure_default 与项目创建路径各多一次保存点/重读；导出为同步全量
  重算哈希，大项目耗时随 W13 评估（可改流式/抽样策略）。
- 未验证项如实标记于验收记录：真实 HTTP/反向代理下的 multipart 上传与
  下载（W13 复测，类比 issue #15）；浏览器端体验（W12）。
