/* 任务详情（W12 升级）：快照（状态徽章）+ 命令（If-Match 版本；409 冲突提示并
 * 自动刷新最新内容）+ 审批面板（W05）+ SSE 事件流（缺口补史计数）。 */

import { useEffect, useState } from 'react';
import { Link, useParams } from 'react-router';
import { useTask, useTaskCommand, useTaskEvents } from '../api/hooks';
import { ApiClientError } from '../api/client';
import { StatusBadge } from '../components/StatusBadge';
import { ApprovalPanel } from './ApprovalPanel';

const ACTION_LABELS: Record<string, string> = {
  pause: '暂停',
  resume: '恢复',
  cancel: '取消',
  reply: '回复',
  reconcile: '核查',
  rerun: '重跑',
};

export function TaskDetailPage() {
  const { taskId = '' } = useParams();
  const task = useTask(taskId);
  const command = useTaskCommand(taskId);
  const { events, connected, closed, gapBackfills } = useTaskEvents(taskId);
  const [evidence, setEvidence] = useState('');
  const [conflict, setConflict] = useState(false);

  const snapshot = task.data;
  const version = snapshot?.version ?? 0;

  // 版本冲突：展示提示并刷新查询缓存，确保用户看到最新内容。
  useEffect(() => {
    if (command.isError && command.error instanceof ApiClientError && command.error.code === 'VERSION_CONFLICT') {
      setConflict(true);
      void task.refetch();
    }
  }, [command.isError, command.error, task]);

  function sendAction(action: string) {
    const body: Record<string, unknown> = { action };
    if (action === 'reconcile') body['evidence'] = evidence || '（无）';
    if (action === 'reply') body['input_ref'] = evidence;
    command.mutate({ ...body, version } as never);
  }

  const errorMessage =
    command.isError && command.error instanceof ApiClientError && command.error.code === 'VERSION_CONFLICT'
      ? null
      : command.isError
        ? command.error instanceof Error
          ? command.error.message
          : '命令失败'
        : null;

  return (
    <div>
      <div className="panel">
        <h2>
          任务 <Link to="/tasks">/ 返回</Link>
        </h2>
        {task.isLoading ? <p className="muted">加载中…</p> : null}
        {task.isError ? (
          <p className="error" role="alert">
            {task.error instanceof Error ? task.error.message : '加载失败'}
          </p>
        ) : null}
        {conflict ? (
          <p className="conflict-banner" role="status">
            ↺ 版本冲突：任务已被其他设备更新，已为你展示最新内容，请确认后再操作。
          </p>
        ) : null}
        {snapshot ? (
          <div>
            <p>
              <StatusBadge status={snapshot.status} />{' '}
              <span className="muted">
                版本 {snapshot.version} ・ 类型 {snapshot.kind} ・ seq {snapshot.last_seq}
              </span>
            </p>
            <p style={{ overflowWrap: 'anywhere' }}>{snapshot.goal}</p>
            <div className="actions">
              {(snapshot.available_actions ?? []).map((action) => (
                <button
                  key={action}
                  type="button"
                  className={action === 'cancel' ? 'danger' : 'secondary'}
                  disabled={command.isPending}
                  onClick={() => sendAction(action)}
                >
                  {ACTION_LABELS[action] ?? action}
                </button>
              ))}
            </div>
            {(snapshot.available_actions ?? []).includes('reconcile') ||
            (snapshot.available_actions ?? []).includes('reply') ? (
              <div className="row" style={{ marginTop: 12 }}>
                <label htmlFor="evidence">核查证据 / 回复内容</label>
                <textarea
                  id="evidence"
                  value={evidence}
                  onChange={(e) => setEvidence(e.target.value)}
                  rows={2}
                />
              </div>
            ) : null}
            {errorMessage ? (
              <p className="error" role="alert">{errorMessage}</p>
            ) : null}
          </div>
        ) : null}
      </div>

      <div className="panel">
        <h2>
          事件流{' '}
          <span className="muted">
            {closed ? '（任务已结束）' : connected ? '（已连接）' : '（连接中/重连）'}
          </span>
          {gapBackfills > 0 ? (
            <span className="muted"> ・ 已自动补齐 {gapBackfills} 次缺口</span>
          ) : null}
        </h2>
        <ul className="events">
          {events.map((event) => (
            <li key={event.id}>
              <span className="seq">#{event.id}</span>
              <strong>{event.event}</strong>{' '}
              <span className="muted">
                {typeof event.data['status'] === 'string' ? event.data['status'] : ''}
              </span>
              {typeof event.data['answer'] === 'string' ? (
                <div className="answer" style={{ marginTop: 6, whiteSpace: 'pre-wrap' }}>
                  {event.data['answer']}
                </div>
              ) : null}
              {typeof event.data['delta'] === 'string' ? (
                <div className="muted" style={{ marginTop: 4, whiteSpace: 'pre-wrap' }}>
                  {event.data['delta']}
                </div>
              ) : null}
            </li>
          ))}
          {events.length === 0 ? <li className="muted">暂无事件</li> : null}
        </ul>
      </div>

      <ApprovalPanel taskId={taskId} />
    </div>
  );
}
