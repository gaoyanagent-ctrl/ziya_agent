/* EventBuffer 单元测试（W12 §M12：seq 去重、缺口判定、回拨游标）。 */

import { describe, expect, it } from 'vitest';
import { EventBuffer } from '../api/events';

describe('EventBuffer', () => {
  it('按 seq 升序接受连续事件', () => {
    const buffer = new EventBuffer('task-1');
    expect(buffer.push({ seq: 1, type: 'task.created', payload: {} })).toEqual({
      accepted: true,
      gap: null,
    });
    expect(buffer.push({ seq: 2, type: 'task.status', payload: {} })).toEqual({
      accepted: true,
      gap: null,
    });
    expect(buffer.all.map((event) => event.seq)).toEqual([1, 2]);
    expect(buffer.currentSeq).toBe(2);
  });

  it('丢弃重复与过期事件（seq <= 游标）', () => {
    const buffer = new EventBuffer('task-1');
    buffer.push({ seq: 2, type: 'a', payload: {} });
    const outcome = buffer.push({ seq: 2, type: 'a', payload: {} });
    expect(outcome.accepted).toBe(false);
    expect(buffer.push({ seq: 1, type: 'a', payload: {} }).accepted).toBe(false);
    expect(buffer.all.length).toBe(1);
  });

  it('从游标恢复（after 重放不重复）', () => {
    const buffer = new EventBuffer('task-1', 5);
    expect(buffer.push({ seq: 5, type: 'a', payload: {} }).accepted).toBe(false);
    expect(buffer.push({ seq: 6, type: 'a', payload: {} }).accepted).toBe(true);
  });

  it('检测缺口：expected=游标+1，received=实际收到', () => {
    const buffer = new EventBuffer('task-1');
    buffer.push({ seq: 1, type: 'a', payload: {} });
    const outcome = buffer.push({ seq: 4, type: 'd', payload: {} });
    expect(outcome.gap).toEqual({ expected: 2, received: 4 });
  });

  it('回拨后重放事件去重并入且整体有序', () => {
    const buffer = new EventBuffer('task-1');
    buffer.push({ seq: 1, type: 'a', payload: {} });
    const outcome = buffer.push({ seq: 3, type: 'c', payload: {} });
    expect(outcome.gap).toEqual({ expected: 2, received: 3 });
    buffer.rewind(outcome.gap!.expected - 1); // 回拨到 1
    expect(buffer.currentSeq).toBe(1);
    buffer.push({ seq: 2, type: 'b', payload: {} }); // 服务端重放缺口区间
    buffer.push({ seq: 3, type: 'c', payload: {} }); // 重复，应丢弃
    expect(buffer.all.map((event) => event.seq)).toEqual([1, 2, 3]);
  });

  it('乱序到达仍按 seq 升序输出', () => {
    const buffer = new EventBuffer('task-1', 0);
    buffer.push({ seq: 2, type: 'b', payload: {} });
    expect(buffer.push({ seq: 1, type: 'a', payload: {} }).accepted).toBe(false);
    // seq=1 在游标 2 之前属于重复；缓冲只保留已接受事件且有序
    expect(buffer.all.map((event) => event.seq)).toEqual([2]);
  });
});
