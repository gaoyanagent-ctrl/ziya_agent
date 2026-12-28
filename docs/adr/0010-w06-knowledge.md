# ADR-0010 · W06 知识与记忆技术决策

- **状态** 已采纳（2026-12-28）
- **范围** M06 知识与记忆（W06）；消费 W10 sources 表（ADR-0003）与 §6 API 纪律
  （CSRF/幂等/If-Match）；影响 W08（调研引用落 sources）、W14（记忆召回）、
  图编排（模型上下文唯一出口）的消费方式
- **依据** Atlas-02 §M06/§5（memories 表）/§6，Atlas-03 W06 工单与 AT06 用例，
  issue #5（拾页写路径验证）

## 决策

1. **模型上下文唯一出口**：SearchOutcome.model_context() 是知识进入模型的唯一通道——
   仅 processing_allowed=True 的命中、首轮 ≤6 段（FIRST_ROUND_MAX_BLOCKS）、带引用；
   受限段落（processing_allowed=False，含权限元数据缺失的保守取值）仅向有权用户
   展示引用与标题（正文遮蔽为固定文案），绝不出现在模型上下文。图编排与答案生成
   必须经此出口（「受限段落未进入任何模型」的可审计保证）。
2. **检索管线冻结**：先按项目和权限过滤（源负责项目范围；路由先核验项目访问权），
   再关键词检索；最多 20 条（MAX_SEARCH_HITS）、按 (doc_id, rev, block) 去重、
   首轮 ≤6 段。派生缓存按 (project, query) 键控；撤销/更正记忆后必须清除
   （撤销内容不再召回由数据库状态保证，缓存清除是纪律而非正确性依赖）。
3. **版本号内部裸格式**：引用格式固定 kb://personal/{doc_id}/v{rev}/b{block}，
   v 前缀由格式携带；内部一律裸版本号（normalize_rev）。回读裁决：版本一致 →
   引用可定位；不一致 → 注明「版本已变化：v旧 → v新」并重新获取最新内容；
   引用不存在/非法 → 诚实「无法确认」，绝不猜测。
4. **笔记草稿与确认分离**：草稿（create_draft）零写入，仅展示来源/标题/正文/标签；
   客户确认（confirm_note）才创建收件箱条目（rag=false、inbox=true），返回文档 ID
   和版本；同一草稿重复确认幂等（只创建一条）。草稿/确认回执存进程内共享存储
   （app.state，单进程部署）；多 worker 部署需升级为持久化草稿表（如实标记，
   首版单进程 uvicorn 部署满足）。首版不提供原文更新/删除能力（端口亦不暴露）。
5. **记忆生命周期**：状态机 proposed → confirmed →（revoked / superseded）终态冻结
   （valid_memory_transition）；候选带项目/来源/置信依据/有效期；可召回 = 已确认
   且未过期；更正创建新记忆（CONFIRMED）+ supersedes_id 指向旧记忆（旧 → SUPERSEDED）；
   撤销立即排除 + 清除派生缓存；删除物理删行并返回保留范围说明（检查点独立保留、
   备份到期清理、原始资料独立保留）。API 纪律：If-Match 版本（409 冲突）、
   CSRF、删除返回保留说明；幂等键用于产生副作用的 POST（笔记确认）。
6. **拾页适配器与真实联调**：ShiyeMcpSource（streamable-http JSON-RPC）映射
   search/get_block/get_document/create_inbox_note；令牌只从文件路径读取
   （read_token，绝不打印/入库）；权限元数据缺失 → processing_allowed 保守 False。
   2026-12-28 真实联调通过：恰好一条可丢弃笔记（inbox=true、rag=false，tags 为
   字符串类型——实测修正），回读验证 verify_count=1，删除清理成功
   （证据 docs/acceptance/evidence/2026-12-28-W06-kb-write-probe.json）。
   kb:ask/kb_add_url 仍不启用（费用与外发，需用户批准，issue #7 关联）。
7. **诚实拒绝回退**：kb_endpoint/kb_token_file 未配置 → UnavailableKnowledgeSource
   抛 KB_SOURCE_UNAVAILABLE（503），绝不以合成资料冒充真实数据；合成资料集
   （fixtures/knowledge/）仅用于测试与验收（允许/禁止/权限缺失三篇材料）。
8. **事务纪律**（issue #21 教训）：记忆仓储写后提交（W07 模式）；测试会话一律
   with factory() as db 保证关闭，杜绝 idle-in-transaction 持锁阻塞 TRUNCATE。

## 后果

- 正面：AT06 全部操作真实验证（合成资料 + 真实 PostgreSQL + 真实拾页写入联调）；
  模型上下文纪律有单元 + 集成双层守卫；记忆撤销/更正/删除语义冻结可审计。
- 代价/待办：草稿存储为进程内（多 worker 需持久化表）；ToolGateway/图编排的知识
  检索挂接随图编排工单（issue #22/#23 系列）；语义召回待授权语料（§M06 后续）。
