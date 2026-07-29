import { describe, expect, it } from "vitest";
import {
  approvalRequiredPayloadSchema,
  eventEnvelopeSchema,
  isKnownEventType,
  skillMatchedPayloadSchema,
  toolCompletedPayloadSchema,
  toolRequestedPayloadSchema,
} from "../src/index.js";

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

  it("接受工具和审批事件作为已知事件", () => {
    expect(isKnownEventType("tool.started")).toBe(true);
    expect(isKnownEventType("approval.required")).toBe(true);
    expect(isKnownEventType("skill.matched")).toBe(true);
  });

  it("接受工具事件的稳定载荷结构", () => {
    expect(
      toolRequestedPayloadSchema.safeParse({
        tool_call_id: "tool-1",
        name: "calculator",
        status: "requested",
        risk_level: "low",
        arguments_preview: "{\"expression\":\"1+2\"}",
      }).success,
    ).toBe(true);
    expect(
      toolCompletedPayloadSchema.safeParse({
        tool_call_id: "tool-1",
        name: "calculator",
        status: "completed",
        risk_level: "low",
        result_preview: "3",
      }).success,
    ).toBe(true);
    expect(
      approvalRequiredPayloadSchema.safeParse({
        approval_id: "approval-tool-1",
        tool_call_id: "tool-1",
        name: "calculator",
        status: "approval.required",
        risk_level: "high",
        reason: "工具需要人工审批才能执行",
        arguments_preview: "{\"expression\":\"1+2\"}",
      }).success,
    ).toBe(true);
    expect(
      skillMatchedPayloadSchema.safeParse({
        skill_key: "writer",
        scope: "user",
        name: "写作助手",
        version: "1.0.0",
        reason: "explicit",
        status: "matched",
        content_hash: "hash",
      }).success,
    ).toBe(true);
  });
});
