/* 任务详情（W12 升级 + W20 审查修复）：快照（状态徽章）+ 命令（If-Match 版本；409 冲突提示并
 * 自动刷新最新内容）+ 审批面板（W05）+ SSE 事件流（缺口补史计数）。
 *
 * A01：核查命令必须给出明确结论与有效证据；不再自动填入占位文本「（无）」。
 * A02：回复命令按 Atlas-02 §6 发送 input_ref；命令体使用契约类型，移除强制转换。
 * B01：核查须逐笔选择目标操作（op_key），账本列出全部 UNKNOWN 待核查操作。 */

import { useEffect, useState } from 'react';
import { Link, useParams } from 'react-router';
import { useOperations, useTask, useTaskCommand, useTaskEvents } from '../api/hooks';
import { ApiClientError } from '../api/client';
import type { CommandRequest } from '../api/types';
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

type TaskAction = NonNullable<CommandRequest['action']>;

const TASK_ACTIONS: readonly string[] = [
  'pause',
  'resume',
  'cancel',
  'reply',
  'reconcile',
  'rerun',
];

function isTaskAction(value: string): value is TaskAction {
  return TASK_ACTIONS.includes(value);
}

type ReconcileResolution = NonNullable<NonNullable<CommandRequest['resolution']>>;

export function TaskDetailPage() {
  const { taskId = '' } = useParams();
  const task = useTask(taskId);
  const command = useTaskCommand(taskId);
  const { events, connected, closed, gapBackfills } = useTaskEvents(taskId);
  const [evidence, setEvidence] = useState('');
  const [resolution, setResolution] = useState<'' | ReconcileResolution>('');
  const [conflict, setConflict] = useState(false);
  const [localError, setLocalError] = useState<string | null>(null);
  const [targetOpKey, setTargetOpKey] = useState('');

  const snapshot = task.data;
  const version = snapshot?.version ?? 0;
  const operations = useOperations(taskId);
  // B01：账本中全部 UNKNOWN 操作逐笔列出，作为核查目标候选
  const unknownOperations = (operations.data?.items ?? []).filter(
    (item) => item.state === 'UNKNOWN',
  );

  // 版本冲突：展示提示并刷新查询缓存，确保用户看到最新内容。
  useEffect(() => {
    if (command.isError && command.error instanceof ApiClientError && command.error.code === 'VERSION_CONFLICT') {
      setConflict(true);
      void task.refetch();
    }
  }, [command.isError, command.error, task]);

  // B01：所选目标笔已不在待核查列表（例如已被其他设备核查）时清空选择
  useEffect(() => {
    if (targetOpKey && !unknownOperations.some((item) => item.op_key === targetOpKey)) {
      setTargetOpKey('');
    }
  }, [targetOpKey, unknownOperations]);

  function sendAction(action: string) {
    setLocalError(null);
    if (!isTaskAction(action)) {
      setLocalError('未知命令类型');
      return;
    }
    // 契约中 evidence/input_ref 带默认值（openapi-typescript 标记为必填），
    // 此处显式初始化空串，按命令类型覆写。
    const body: CommandRequest = { action, evidence: '', input_ref: '', op_key: '' };
    if (action === 'reconcile') {
      // A01：明确结论 + 有效证据缺一不可，前端先行拦截（后端同样校验）
      if (!resolution) {
        setLocalError('核查必须选择明确结论（下游已成功 / 确认未执行）');
        return;
      }
      if (!evidence.trim()) {
        setLocalError('核查必须附带有效证据');
        return;
      }
      // B01：账本存在多笔待核查操作时，必须选定目标笔
      if (unknownOperations.length > 0 && !targetOpKey) {
        setLocalError('账本存在待核查操作，请先选择核查目标笔');
        return;
      }
      body.resolution = resolution;
      body.evidence = evidence;
      body.op_key = targetOpKey;
    }
    if (action === 'reply') {
      // A02：回复内容经 input_ref 字段提交（Atlas-02 §6）
      if (!evidence.trim()) {
        setLocalError('回复内容不能为空');
        return;
      }
      body.input_ref = evidence;
    }
    command.mutate({ ...body, version });
  }

  const errorMessage =
    localError ??
    (command.isError && command.error instanceof ApiClientError && command.error.code === 'VERSION_CONFLICT'
      ? null
      : command.isError
        ? command.error instanceof Error
          ? command.error.message
          : '命令失败'
        : null);

  const availableActions = snapshot?.available_actions ?? [];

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
              {availableActions.map((action) => (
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
            {availableActions.includes('reconcile') || availableActions.includes('reply') ? (
              <div className="row" style={{ marginTop: 12 }}>
                {availableActions.includes('reconcile') ? (
                  <>
                    <div style={{ marginBottom: 8 }}>
                      <p className="muted" style={{ margin: '0 0 4px' }}>
                        待核查操作（{unknownOperations.length} 笔）：
                      </p>
                      {unknownOperations.length === 0 ? (
                        <p className="muted" style={{ margin: 0 }}>
                          账本无 UNKNOWN 操作，核查按任务级处理。
                        </p>
                      ) : (
                        unknownOperations.map((item) => (
                          <label key={item.op_key} style={{ display: 'block', margin: '2px 0' }}>
                            <input
                              type="radio"
                              name="reconcile-target"
                              value={item.op_key}
                              checked={targetOpKey === item.op_key}
                              onChange={() => setTargetOpKey(item.op_key)}
                            />{' '}
                            {item.tool} / {item.logical_step}
                            <span className="muted">（{item.op_key}）</span>
                          </label>
                        ))
                      )}
                    </div>
                    <label htmlFor="resolution">
                      核查结论
                      <select
                        id="resolution"
                        value={resolution}
                        onChange={(e) => setResolution(e.target.value as '' | ReconcileResolution)}
                        style={{ marginLeft: 8 }}
                      >
                        <option value="">请选择…</option>
                        <option value="succeeded">下游已成功（恢复任务）</option>
                        <option value="not_executed">确认未执行（取消任务）</option>
                      </select>
                    </label>
                  </>
                ) : null}
                <label htmlFor="evidence" style={{ display: 'block', marginTop: 8 }}>
                  {availableActions.includes('reconcile') ? '核查证据' : '回复内容'}（必填）
                  <textarea
                    id="evidence"
                    value={evidence}
                    onChange={(e) => setEvidence(e.target.value)}
                    rows={2}
                    style={{ display: 'block', width: '100%' }}
                  />
                </label>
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
