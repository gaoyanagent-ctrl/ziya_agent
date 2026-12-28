# ADR-0016：W16 模型配置功能（供应商管理 + 用途路由偏好）

- **状态**：已接受（2026-12-28）
- **关联**：Atlas-02 §M04（模型网关）、ADR-0007（W04 路由口径）、issues.md #31

## 背景

W04 交付的模型网关以受信 JSON（deploy/model-providers.json）配置供应商，
改动需要改文件、重启服务；用户希望有一个完整的模型配置功能：页面上即可
接入各种模型（供应商/模型清单/密钥路径/质量分/价格），并按用途（chat/
research/knowledge/build/learn/summary/notify）指定偏好供应商。

## 决策

1. **DB 为准 + JSON 引导**：新增 app.model_providers 与 app.model_routes 表
   （迁移 0011）。表空时用受信 JSON 种子导入（bootstrap），此后 DB 为准；
   JSON 仅作首次引导与灾备参照，不做双向同步（避免双源漂移）。
2. **密钥纪律不变**：供应商配置只存密钥文件路径（api_key_file）；API 与页面
   绝不读取、回显密钥内容（Atlas-01 安全基线，不因配置功能放宽）。
3. **路由是偏好而非强制**：用途路由只表达偏好；最终模型选择仍经 W04 隐私
   过滤（select_candidates/order_candidates）与质量排序。配置不能把私有
   任务强制路由到云供应商——隐私出口边界（private_net/cloud 类别）为
   W04 冻结口径，本功能不可绕过。
4. **一致性校验**：路由 upsert 校验 provider 存在且 model_id ∈ provider.models
   （422 MODEL_NOT_LISTED）；删除被路由引用的供应商 → 409 PROVIDER_IN_USE
   （阻断而非静默改路由——用户显式决策优先）。
5. **创建幂等**：POST 供应商必须携带 Idempotency-Key（同键同体重放原响应，
   异体 409），与既有写接口口径一致；PATCH/DELETE 沿用 CSRF + 同源守卫，
   无 If-Match（单管理员本地部署，沿用 schedules 先例）。
6. **路由日志只读**：页面展示网关路由日志（var/model-routing-log.jsonl）尾部
   N 行（≤200），FileNotFound → 空列表；日志由 W04 网关写入，本功能不写。
7. **前端**：ModelsPage 真实页面替换 W12 占位（供应商列表/新增编辑/启停/
   删除二次确认 + 用途路由编辑器 + 生效视图 + 路由日志 + 诚实说明）。

## 后果

- 正面：供应商接入不再改文件重启；用途偏好可管理、可审计（生效视图 +
  路由日志）；隐私边界与密钥纪律零降级。
- 代价/诚实标记：worker 按用途路由的运行时消费（图编排分派）未落地，
  当前路由为保存态偏好（issues.md #31，与 #22/#23/#24/#27/#29 同批）；
  价格字段仅透传展示（无报价接口时记 null，未知价格口径沿用 W04）；
  多用户场景未考虑（单管理员部署，owner_id 已预留）。
