/* 测试基建：jest-dom 断言 + MSW 服务器 + jsdom 缺失的 EventSource 桩。 */

import "@testing-library/jest-dom/vitest";
import { afterAll, afterEach, beforeAll } from "vitest";
import { server } from "./mocks/server";

beforeAll(() => server.listen());
afterEach(() => server.resetHandlers());
afterAll(() => server.close());

if (typeof globalThis.EventSource === "undefined") {
  class FakeEventSource {
    onopen: (() => void) | null = null;
    onerror: (() => void) | null = null;
    static instances: FakeEventSource[] = [];
    closed = false;
    listeners = new Map<string, Set<(message: MessageEvent) => void>>();

    constructor(public url: string) {
      FakeEventSource.instances.push(this);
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
    /** 测试辅助：模拟服务端推送一帧。 */
    emit(type: string, data: Record<string, unknown>, lastEventId = "1") {
      const message = { data: JSON.stringify(data), lastEventId } as MessageEvent;
      for (const handler of this.listeners.get(type) ?? []) handler(message);
    }
  }
  globalThis.EventSource = FakeEventSource as unknown as typeof EventSource;
}
