/* 任务事件流去重与缺口恢复（W12 §M12：以 task_id 和 seq 去重；
 * 发现缺口时先补历史，再刷新查询缓存；网络重连后重新读取任务状态）。
 *
 * 纯逻辑模块：缓冲、去重、缺口判定与回拨游标，便于单元测试。
 */

export interface EventEnvelope {
  seq: number;
  type: string;
  payload: Record<string, unknown>;
}

export interface BufferOutcome {
  /** 去重后是否接受了新事件 */
  accepted: boolean;
  /** 检测到的缺口（expected=应到的下一个 seq，received=实际收到）；无缺口为 null */
  gap: { expected: number; received: number } | null;
}

export class EventBuffer {
  readonly taskId: string;
  private lastSeq: number;
  private events: EventEnvelope[] = [];
  private seen = new Set<number>();

  constructor(taskId: string, cursor = 0) {
    this.taskId = taskId;
    this.lastSeq = cursor;
    for (let seq = 1; seq <= cursor; seq += 1) this.seen.add(seq);
  }

  get currentSeq(): number {
    return this.lastSeq;
  }

  /** 已接受事件（按 seq 升序）。 */
  get all(): EventEnvelope[] {
    return [...this.events].sort((a, b) => a.seq - b.seq);
  }

  /** 推入事件：已见 seq → 重复丢弃；seq <= 游标 → 过期丢弃；seq > 游标+1 → 记录缺口。
   * 游标回拨（补历史）后重放的未见过事件仍会接受，实现真正的去重合并。 */
  push(envelope: EventEnvelope): BufferOutcome {
    if (this.seen.has(envelope.seq)) {
      return { accepted: false, gap: null };
    }
    this.seen.add(envelope.seq);
    if (envelope.seq <= this.lastSeq) {
      return { accepted: false, gap: null };
    }
    const gap =
      envelope.seq > this.lastSeq + 1
        ? { expected: this.lastSeq + 1, received: envelope.seq }
        : null;
    this.lastSeq = envelope.seq;
    this.events.push(envelope);
    return { accepted: true, gap };
  }

  /**
   * 缺口补历史：游标回拨到缺口起点（已收事件保留，重放事件去重后并入）。
   * 调用方应以 after=回拨游标 重连事件流，由服务端重放缺失区间。
   */
  rewind(cursor: number): void {
    this.lastSeq = cursor;
  }
}
