/* 任务页（W12 升级）：创建（幂等键自动携带）+ 列表（状态徽章 + 游标加载更多）。 */

import { useState, type FormEvent } from 'react';
import { Link } from 'react-router';
import { apiRequest } from '../api/client';
import { useCreateTask, useTasks } from '../api/hooks';
import { PageState } from '../components/PageState';
import { StatusBadge } from '../components/StatusBadge';
import type { TaskListItem, TaskListResponse } from '../api/types';

const KIND_LABELS: Record<string, string> = {
  chat: '对话',
  research: '调研',
  knowledge: '知识',
  build: '构建',
  learn: '学习',
};

export function TasksPage() {
  const tasks = useTasks();
  const createTask = useCreateTask();
  const [kind, setKind] = useState('research');
  const [publicSearch, setPublicSearch] = useState(false);
  const [goal, setGoal] = useState('');
  const [projectId, setProjectId] = useState('');
  const [extraItems, setExtraItems] = useState<TaskListItem[]>([]);
  const [loadingMore, setLoadingMore] = useState(false);

  const items = [...(tasks.data?.items ?? []), ...extraItems];
  const nextCursor = tasks.data?.next_cursor ?? null;

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    const body: Record<string, unknown> = { kind, goal };
    if (kind === 'research' && publicSearch) {
      body['privacy'] = 'public';
      body['requested_scopes'] = ['web.public.read'];
      setPublicSearch(false);
    }
    if (projectId) body['project_id'] = projectId;
    createTask.mutate(body as never);
    setGoal('');
  }

  async function onLoadMore() {
    if (!nextCursor) return;
    setLoadingMore(true);
    try {
      const page = await apiRequest<TaskListResponse>(
        '/api/v1/tasks?limit=50&cursor=' + encodeURIComponent(nextCursor),
      );
      setExtraItems((list) => [...list, ...page.items]);
    } finally {
      setLoadingMore(false);
    }
  }

  const error = tasks.error instanceof Error ? tasks.error.message : tasks.isError ? '加载失败' : null;

  return (
    <div>
      <div className="panel">
        <h2>创建任务</h2>
        <form onSubmit={onSubmit}>
          <div className="row inline">
            <div className="row" style={{ flex: 1 }}>
              <label htmlFor="kind">类型</label>
              <select id="kind" value={kind} onChange={(e) => { setKind(e.target.value); setPublicSearch(false); }}>
                {Object.entries(KIND_LABELS).map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </select>
            </div>
            <div className="row" style={{ flex: 3 }}>
              <label htmlFor="goal">目标</label>
              <input
                id="goal"
                value={goal}
                onChange={(e) => setGoal(e.target.value)}
                placeholder="例如：整理本周 LangGraph 文档变化"
                required
              />
            </div>
          </div>
          {kind === 'research' && (
            <label>
              <input type="checkbox" checked={publicSearch}
                onChange={(e) => setPublicSearch(e.target.checked)} />
              允许本次公开联网搜索（目标原文会发送给搜索引擎，请勿填写私密内容）
            </label>
          )}
          <div className="row">
            <label htmlFor="project">项目 ID（可选，留空进个人收件箱；构建类必填）</label>
            <input
              id="project"
              value={projectId}
              onChange={(e) => setProjectId(e.target.value)}
              placeholder="留空即可"
            />
          </div>
          {createTask.isError ? (
            <p className="error" role="alert">
              {createTask.error instanceof Error ? createTask.error.message : '创建失败'}
            </p>
          ) : null}
          <button type="submit" disabled={createTask.isPending || !goal.trim()}>
            提交任务
          </button>
        </form>
      </div>

      <div className="panel">
        <h2>任务列表</h2>
        <PageState
          loading={tasks.isLoading}
          error={error}
          empty={items.length === 0}
          emptyText="暂无任务"
          onRetry={() => void tasks.refetch()}
        >
          <table>
            <thead>
              <tr>
                <th>状态</th>
                <th>类型</th>
                <th>目标</th>
                <th>创建时间</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {items.map((task) => (
                <tr key={task.id}>
                  <td>
                    <StatusBadge status={task.status} />
                  </td>
                  <td>{KIND_LABELS[task.kind] ?? task.kind}</td>
                  <td style={{ overflowWrap: 'anywhere' }}>{task.goal ?? task.id.slice(0, 8)}</td>
                  <td className="muted">{task.created_at.slice(0, 19).replace('T', ' ')}</td>
                  <td>
                    <Link to={'/tasks/' + task.id}>详情</Link>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {nextCursor ? (
            <button type="button" className="secondary" disabled={loadingMore} onClick={onLoadMore}>
              {loadingMore ? '加载中…' : '加载更多'}
            </button>
          ) : null}
        </PageState>
      </div>
    </div>
  );
}
