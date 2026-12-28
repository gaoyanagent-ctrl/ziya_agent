/* 诚实占位页（W12 §M12）：技能/模型管理。
 * 后端尚无对应 API（见 issues.md），禁止展示虚构状态。
 * 学习页已于 W14 真实接入（src/pages/LearnPage.tsx）。 */

import { Link } from 'react-router';

function PlaceholderPanel({
  title,
  status,
  plan,
}: {
  title: string;
  status: string;
  plan: string;
}) {
  return (
    <div className="panel">
      <h2>{title}</h2>
      <p role="status">
        <span className="badge tone-waiting">未接入</span> {status}
      </p>
      <p className="muted">{plan}</p>
      <Link to="/">返回首页</Link>
    </div>
  );
}

export function SkillsPage() {
  return (
    <PlaceholderPanel
      title="技能"
      status="技能目录管理（安装/启停/版本）后端 API 尚未提供。"
      plan="计划：技能将由执行器白名单与策略引擎（W05）管控，UI 待后端契约确定后接入；当前不展示虚构的技能列表。"
    />
  );
}

export function ModelsPage() {
  return (
    <PlaceholderPanel
      title="模型"
      status="模型配置与回归基准管理后端 API 尚未提供。"
      plan="计划：模型供应商契约测试以 ATLAS_SPARK_CONTRACT 开关门控（W13），届时本页展示契约测试结果与基线对比；当前仅健康检查可见模型服务在线状态（见设置页）。"
    />
  );
}
