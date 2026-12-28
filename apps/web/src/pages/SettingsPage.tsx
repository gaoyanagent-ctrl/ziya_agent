/* 设置页（W12 §M12）：设备会话管理（吊销需二次确认）+ 服务健康 +
 * 站内通知收件箱（标记已读）。 */

import { useState } from 'react';
import { useAuth } from '../auth';
import {
  useHealth,
  useMarkNotificationRead,
  useNotifications,
  useRevokeSession,
  useSessions,
} from '../api/hooks';
import { PageState } from '../components/PageState';
import { StatusBadge } from '../components/StatusBadge';

export function SettingsPage() {
  const sessions = useSessions();
  const revoke = useRevokeSession();
  const health = useHealth();
  const notifications = useNotifications();
  const markRead = useMarkNotificationRead();
  const { logout } = useAuth();
  const [confirmRevokeId, setConfirmRevokeId] = useState<string | null>(null);

  const currentId = sessions.data?.find((item) => item.current)?.id;

  return (
    <div>
      <div className="panel">
        <h2>服务健康</h2>
        {health.isLoading ? (
          <p className="muted">检查中…</p>
        ) : health.isError ? (
          <p className="error" role="alert">
            {health.error instanceof Error ? health.error.message : '健康检查失败'}
          </p>
        ) : (
          <ul className="health-list">
            <li>
              服务版本 <strong>{health.data?.version}</strong> ・ 时区 {health.data?.tz}
            </li>
            <li>
              模型服务（spark）：
              <StatusBadge status={health.data?.integrations.spark ? 'SENT' : 'FAILED'} />
            </li>
            <li>
              知识库（kb）：
              <StatusBadge status={health.data?.integrations.kb ? 'SENT' : 'FAILED'} />
            </li>
            <li>
              执行器（executor）：
              <StatusBadge status={health.data?.integrations.executor ? 'SENT' : 'FAILED'} />
            </li>
          </ul>
        )}
      </div>

      <div className="panel">
        <h2>设备会话</h2>
        <PageState
          loading={sessions.isLoading}
          error={
            sessions.error instanceof Error ? sessions.error.message : sessions.isError ? '加载失败' : null
          }
          empty={(sessions.data?.length ?? 0) === 0}
          emptyText="暂无活动会话。"
          onRetry={() => void sessions.refetch()}
        >
          <ul className="session-list">
            {(sessions.data ?? []).map((item) => (
              <li key={item.id} className="session-item">
                <div>
                  <strong>{item.device}</strong>
                  {item.current ? <span className="badge running">当前设备</span> : null}
                  <p className="muted">
                    最近活跃 {item.last_seen_at?.slice(0, 19).replace('T', ' ') ?? '未知'} ・ 到期{' '}
                    {item.expires_at?.slice(0, 19).replace('T', ' ') ?? '未知'}
                  </p>
                </div>
                <div className="actions">
                  {item.current ? null : confirmRevokeId === item.id ? (
                    <>
                      <button
                        type="button"
                        className="danger"
                        disabled={revoke.isPending}
                        onClick={() =>
                          revoke.mutate(item.id, {
                            onSuccess: () => setConfirmRevokeId(null),
                          })
                        }
                      >
                        确认吊销
                      </button>
                      <button
                        type="button"
                        className="secondary"
                        onClick={() => setConfirmRevokeId(null)}
                      >
                        取消
                      </button>
                    </>
                  ) : (
                    <button
                      type="button"
                      className="danger"
                      disabled={item.id === currentId}
                      onClick={() => setConfirmRevokeId(item.id)}
                    >
                      吊销
                    </button>
                  )}
                </div>
              </li>
            ))}
          </ul>
          <button type="button" className="secondary" onClick={() => void logout()}>
            注销当前设备
          </button>
        </PageState>
      </div>

      <div className="panel">
        <h2>通知收件箱</h2>
        <PageState
          loading={notifications.isLoading}
          error={
            notifications.error instanceof Error
              ? notifications.error.message
              : notifications.isError
                ? '加载失败'
                : null
          }
          empty={(notifications.data?.items.length ?? 0) === 0}
          emptyText="暂无通知。"
          onRetry={() => void notifications.refetch()}
        >
          <ul className="notification-list">
            {(notifications.data?.items ?? []).map((item) => (
              <li key={item.notification_id} className="notification-item">
                <div>
                  <strong>{item.title}</strong>
                  {item.read_at ? null : <span className="badge tone-waiting">未读</span>}
                  <p>{item.body}</p>
                  <p className="muted">
                    渠道 {item.channel} ・ 状态 <StatusBadge status={item.status} />
                  </p>
                </div>
                {item.read_at ? null : (
                  <button
                    type="button"
                    className="secondary"
                    disabled={markRead.isPending}
                    onClick={() => markRead.mutate(item.notification_id)}
                  >
                    标记已读
                  </button>
                )}
              </li>
            ))}
          </ul>
        </PageState>
      </div>
    </div>
  );
}
