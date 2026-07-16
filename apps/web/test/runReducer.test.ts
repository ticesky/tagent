import { describe, expect, it } from "vitest";
import { initialStream, reduceRun } from "../src/runReducer";

describe("运行事件Reducer", () => {
  it("增量拼接并忽略未来未知事件", () => {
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
    });
    expect(future.content).toBe("你好");
    expect(future.lastSeq).toBe(3);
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
});
