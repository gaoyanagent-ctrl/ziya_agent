/* 任务事件流测试（W12 §M12）：缺口检测 → 游标回拨重连（after）→ 补史去重。 */

import { screen, waitFor } from '@testing-library/react';
import { TaskDetailPage } from '../pages/TaskDetailPage';
import { renderPage } from './helpers';

class SeqEventSource {
  static instances: SeqEventSource[] = [];
  listeners = new Map<string, Set<(message: MessageEvent) => void>>();
  closed = false;

  constructor(public url: string) {
    SeqEventSource.instances.push(this);
  }
  addEventListener(type: string, handler: (message: MessageEvent) => void) {
    if (!this.listeners.has(type)) this.listeners.set(type, new Set());
    this.listeners.get(type)?.add(handler);
  }
  removeEventListener(type: string, handler: (message: MessageEvent) => void) {
    this.listeners.get(type)?.delete(handler);
  }
  close() {
    this.closed = true;
  }
  emit(type: string, data: Record<string, unknown>, seq: number) {
    const message = { data: JSON.stringify(data), lastEventId: String(seq) } as MessageEvent;
    for (const handler of this.listeners.get(type) ?? []) handler(message);
  }
}

describe('useTaskEvents 缺口恢复', () => {
  beforeEach(() => {
    SeqEventSource.instances = [];
    globalThis.EventSource = SeqEventSource as unknown as typeof EventSource;
  });

  it('发现 seq 缺口后以 after=缺口起点-1 重连并补齐事件', async () => {
    renderPage(<TaskDetailPage />, '/tasks/abc', '/tasks/:taskId');
    await waitFor(() => {
      expect(SeqEventSource.instances.length).toBeGreaterThan(0);
    });
    const first = SeqEventSource.instances[0];

    first.emit('task.status', { seq: 1, status: 'RUNNING' }, 1);
    // 跳到 seq=3：应检测到缺口（期望 2）
    first.emit('artifact.ready', { seq: 3 }, 3);

    await waitFor(() => {
      expect(SeqEventSource.instances.length).toBe(2);
    });
    const second = SeqEventSource.instances[1];
    expect(second.url).toContain('/events?after=1');
    expect(first.closed).toBe(true);

    // 服务端重放缺口区间
    second.emit('step.started', { seq: 2 }, 2);
    second.emit('artifact.ready', { seq: 3 }, 3); // 重复，应去重

    await waitFor(() => {
      expect(screen.getByText(/已自动补齐 1 次缺口/)).toBeInTheDocument();
    });
    const items = document.querySelectorAll('ul.events li .seq');
    const seqs = Array.from(items).map((node) => node.textContent);
    expect(seqs).toContain('#1');
    expect(seqs).toContain('#2');
    expect(seqs.filter((text) => text === '#3').length).toBe(1); // 去重
  });
});
