import { describe, expect, it } from "vitest";
import { initialStream, reduceRun } from "../src/runReducer";

describe("运行事件Reducer", () => {
  it("增量拼接并记录工具状态", () => {
    const base = {
      id: "1",
      seq: 1,
      schema_version: "1.0" as const,
      run_id: "run",
      thread_id: "thread",
      payload: {},
    };
    const started = reduceRun(initialStream, {
      ...base,
      type: "run.started",
      payload: { status: "running" },
    });
    const delta = reduceRun(started, {
      ...base,
      id: "2",
      seq: 2,
      type: "message.delta",
      payload: { delta: "你好" },
    });
    const future = reduceRun(delta, {
      ...base,
      id: "3",
      seq: 3,
      type: "tool.started",
      payload: {
        tool_call_id: "tool-1",
        name: "calculator",
        status: "started",
        risk_level: "low",
        arguments_preview: "{\"expression\":\"1+2\"}",
      },
    });
    expect(future.content).toBe("你好");
    expect(future.lastSeq).toBe(3);
    expect(future.toolEvents[0]).toMatchObject({
      toolCallId: "tool-1",
      name: "calculator",
      status: "started",
    });
  });

  it("仍然安全忽略后续未实现事件", () => {
    const base = {
      id: "1",
      seq: 1,
      schema_version: "1.0" as const,
      run_id: "run",
      thread_id: "thread",
      payload: {},
    };
    const started = reduceRun(initialStream, {
      ...base,
      type: "run.started",
      payload: { status: "running" },
    });
    const future = reduceRun(started, {
      ...base,
      id: "2",
      seq: 2,
      type: "skill.started",
    });
    expect(future.lastSeq).toBe(2);
    expect(future.toolEvents).toHaveLength(0);
  });

  it("重复增量不拼接且同序号快照覆盖草稿", () => {
    const base = {
      id: "1",
      seq: 1,
      schema_version: "1.0" as const,
      run_id: "run",
      thread_id: "thread",
      payload: {},
    };
    const delta = reduceRun(initialStream, {
      ...base,
      type: "message.delta",
      payload: { delta: "旧" },
    });
    const duplicate = reduceRun(delta, {
      ...base,
      type: "message.delta",
      payload: { delta: "旧" },
    });
    const snapshot = reduceRun(duplicate, {
      ...base,
      type: "message.snapshot",
      payload: { content: "权威草稿", status: "streaming" },
    });
    expect(duplicate.content).toBe("旧");
    expect(snapshot.content).toBe("权威草稿");
  });

  it("工具完成事件会覆盖同一工具调用的状态", () => {
    const base = {
      id: "1",
      seq: 1,
      schema_version: "1.0" as const,
      run_id: "run",
      thread_id: "thread",
      payload: {
        tool_call_id: "tool-1",
        name: "calculator",
        risk_level: "low",
      },
    };
    const requested = reduceRun(initialStream, {
      ...base,
      type: "tool.requested",
      payload: { ...base.payload, status: "requested" },
    });
    const completed = reduceRun(requested, {
      ...base,
      id: "2",
      seq: 2,
      type: "tool.completed",
      payload: {
        ...base.payload,
        status: "completed",
        result_preview: "3",
      },
    });

    expect(completed.toolEvents).toHaveLength(1);
    expect(completed.toolEvents[0]).toMatchObject({
      status: "completed",
      resultPreview: "3",
    });
  });

  it("审批事件会进入工具状态区", () => {
    const base = {
      id: "1",
      seq: 1,
      schema_version: "1.0" as const,
      run_id: "run",
      thread_id: "thread",
      payload: {
        tool_call_id: "tool-1",
        approval_id: "approval-1",
        name: "calculator",
        risk_level: "high",
        arguments_preview: "{\"expression\":\"1+2\"}",
      },
    };
    const approval = reduceRun(initialStream, {
      ...base,
      type: "approval.required",
      payload: {
        ...base.payload,
        status: "approval.required",
        reason: "工具需要人工审批才能执行",
      },
    });

    expect(approval.toolEvents).toHaveLength(1);
    expect(approval.toolEvents[0]).toMatchObject({
      toolCallId: "tool-1",
      approvalId: "approval-1",
      status: "approval.required",
      message: "工具需要人工审批才能执行",
    });
  });

  it("Skill匹配事件会进入Skill状态区", () => {
    const skill = reduceRun(initialStream, {
      id: "1",
      seq: 1,
      schema_version: "1.0",
      type: "skill.matched",
      run_id: "run",
      thread_id: "thread",
      payload: {
        skill_key: "writer",
        scope: "user",
        name: "写作助手",
        version: "1.0.0",
        reason: "explicit",
        status: "matched",
        content_hash: "hash",
      },
    });

    expect(skill.skillEvents).toHaveLength(1);
    expect(skill.skillEvents[0]).toMatchObject({
      skillKey: "writer",
      scope: "user",
      status: "matched",
      reason: "explicit",
    });
  });

  it("历史原文命中事件会进入调试状态区且不影响正文", () => {
    const history = reduceRun(initialStream, {
      id: "1",
      seq: 1,
      schema_version: "1.0",
      type: "history.retrieved",
      run_id: "run",
      thread_id: "thread",
      payload: {
        injected_count: 1,
        hits: [
          {
            message_id: "message-1",
            thread_id: "thread",
            run_id: "run",
            sequence: 3,
            role: "assistant",
            source_type: "config",
            score: 42,
            snippet: "BASE_URL=https://api.example.com",
            content_hash: "hash",
            filter_reasons: ["keyword:base_url"],
            selected: true,
          },
        ],
      },
    });

    expect(history.historyEvents).toHaveLength(1);
    expect(history.historyEvents[0]).toMatchObject({
      injectedCount: 1,
      hits: [
        {
          messageId: "message-1",
          selected: true,
          score: 42,
        },
      ],
    });
    expect(history.content).toBe("");
  });
});
