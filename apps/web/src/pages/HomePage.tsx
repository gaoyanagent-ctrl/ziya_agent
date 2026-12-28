/* 首页（W12 §M12）：今日概览（通知摘要）+ 待办事项（需行动任务）+ 快捷入口。 */

import { Link } from 'react-router';
import { useHealth, useNotifications, useTasks } from '../api/hooks';
import { PageState } from '../components/PageState';
import { StatusBadge } from '../components/StatusBadge';
import styles from '../styles/ui.module.css';

const NEEDS_ACTION = new Set(['WAITING_APPROVAL', 'WAITING_INPUT', 'QUEUED', 'RUNNING']);

export function HomePage() {
  const tasks = useTasks();
  const notifications = useNotifications();
  const health = useHealth();

  const pending = (tasks.data?.items ?? []).filter((task) => NEEDS_ACTION.has(task.status));
  const unread = (notifications.data?.items ?? []).filter(
    (item) => !item.read_at && item.status !== 'SENT',
  );

  const error =
    tasks.error instanceof Error ? tasks.error.message : tasks.isError ? '加载失败' : null;

  return (
    <div>
      <div className={styles.grid}>
        <div className={styles.card}>
          <p className={styles.cardTitle}>进行中任务</p>
          <p className={styles.metric}>{tasks.data ? pending.length : '…'}</p>
          <Link to="/tasks">查看任务 →</Link>
        </div>
        <div className={styles.card}>
          <p className={styles.cardTitle}>未读通知</p>
          <p className={styles.metric}>{notifications.data ? unread.length : '…'}</p>
          <Link to="/settings">收件箱 →</Link>
        </div>
        <div className={styles.card}>
          <p className={styles.cardTitle}>服务状态</p>
          {health.isLoading ? (
            <p className="muted">检查中…</p>
          ) : health.isError ? (
            <p className="muted">健康检查不可用（不影响其他功能）</p>
          ) : (
            <p className="muted">
              模型 {health.data?.integrations.spark ? '在线' : '离线'} ・ 知识库{' '}
              {health.data?.integrations.kb ? '在线' : '离线'} ・ 执行器{' '}
              {health.data?.integrations.executor ? '在线' : '离线'}
            </p>
          )}
          <Link to="/settings">设置 →</Link>
        </div>
      </div>

      <div className="panel">
        <h2>今日概览</h2>
        <PageState
          loading={tasks.isLoading}
          error={error}
          empty={pending.length === 0}
          emptyText="暂无进行中的任务，一切就绪。"
          onRetry={() => void tasks.refetch()}
        >
          <ul className="todo-list">
            {pending.map((task) => (
              <li key={task.id}>
                <StatusBadge status={task.status} />{' '}
                <Link to={'/tasks/' + task.id}>{task.goal ?? task.id.slice(0, 8)}</Link>
              </li>
            ))}
          </ul>
        </PageState>
      </div>

      <div className="panel">
        <h2>快捷入口</h2>
        <div className="quick-links">
          <Link className="secondary-link" to="/chat">发起对话任务</Link>
          <Link className="secondary-link" to="/knowledge">查知识 / 记笔记</Link>
          <Link className="secondary-link" to="/schedules">管理定时计划</Link>
          <Link className="secondary-link" to="/projects">浏览项目</Link>
        </div>
      </div>
    </div>
  );
}
