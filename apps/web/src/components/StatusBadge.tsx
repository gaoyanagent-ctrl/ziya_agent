/* 状态徽章（W12 §M12：状态不只用颜色表示——符号 + 文字 + 颜色三重表达）。 */

const STATUS_META: Record<string, { symbol: string; label: string; tone: string }> = {
  QUEUED: { symbol: '◌', label: '排队中', tone: 'queued' },
  RUNNING: { symbol: '▶', label: '运行中', tone: 'running' },
  WAITING_APPROVAL: { symbol: '⏸', label: '待审批', tone: 'waiting' },
  WAITING_INPUT: { symbol: '⏸', label: '等待输入', tone: 'waiting' },
  SUCCEEDED: { symbol: '✔', label: '已完成', tone: 'success' },
  FAILED: { symbol: '✘', label: '失败', tone: 'failed' },
  CANCELLED: { symbol: '⊘', label: '已取消', tone: 'cancelled' },
  PENDING: { symbol: '⏳', label: '待处理', tone: 'waiting' },
  APPROVED: { symbol: '✔', label: '已批准', tone: 'success' },
  REJECTED: { symbol: '✘', label: '已拒绝', tone: 'failed' },
  EXPIRED: { symbol: '⊘', label: '已过期', tone: 'cancelled' },
  SENT: { symbol: '✔', label: '已送达', tone: 'success' },
  proposed: { symbol: '◌', label: '提议', tone: 'queued' },
  confirmed: { symbol: '✔', label: '已确认', tone: 'success' },
  revoked: { symbol: '⊘', label: '已撤销', tone: 'cancelled' },
  superseded: { symbol: '↺', label: '已被取代', tone: 'cancelled' },
};

export function statusLabel(status: string): string {
  const meta = STATUS_META[status];
  return meta ? meta.label : status;
}

export function StatusBadge({ status }: { status: string }) {
  const meta = STATUS_META[status];
  const label = meta ? meta.label : status;
  const symbol = meta ? meta.symbol : '·';
  const tone = meta ? meta.tone : 'unknown';
  return (
    <span className={'status-badge tone-' + tone} aria-label={'状态：' + label}>
      <span aria-hidden='true'>{symbol}</span> {label}
    </span>
  );
}
