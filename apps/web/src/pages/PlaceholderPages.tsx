/* 诚实占位页（W12 §M12）：学习/技能/模型管理。
 * 后端尚无对应 API（见 issues.md），禁止展示虚构状态；
 * 学习功能将在 W14 真实接入，此处仅说明现状与计划。 */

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

export function LearnPage() {
  return (
    <PlaceholderPanel
      title="学习"
      status="学习课程（lesson）与进度恢复功能尚未接入后端 API。"
      plan="计划：W14 工单将实现笔记本课节、目标→示例→练习流程、跨设备续学与材料变更提示。完成后本页将展示真实课程进度。"
    />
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
