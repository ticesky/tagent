import { describe, expect, it } from "vitest";
import { eventEnvelopeSchema, isKnownEventType } from "../src/index.js";

describe("SSE 事件契约", () => {
  it("接受稳定的 1.0 事件信封", () => {
    const result = eventEnvelopeSchema.safeParse({
      id: "01900000-0000-7000-8000-000000000001",
      seq: 1,
      schema_version: "1.0",
      type: "message.delta",
      run_id: "run-1",
      thread_id: "thread-1",
      occurred_at: "2026-07-16T17:00:00+08:00",
      payload: { delta: "你" },
    });

    expect(result.success).toBe(true);
  });

  it("将未来工具事件识别为未知事件而不是解析失败", () => {
    expect(isKnownEventType("tool.started")).toBe(false);
  });
});
