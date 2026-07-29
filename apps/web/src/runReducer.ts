import type { RunEvent } from "./types";
export type StreamAction = RunEvent | { type: "reset" };
export interface StreamState {
  runId: string | null;
  status: string;
  content: string;
  lastSeq: number;
  error: string | null;
}
export const initialStream: StreamState = {
  runId: null,
  status: "idle",
  content: "",
  lastSeq: 0,
  error: null,
};
function text(value: unknown, fallback = ""): string {
  return typeof value === "string" ? value : fallback;
}
export function reduceRun(
  state: StreamState,
  event: StreamAction,
): StreamState {
  if (!("run_id" in event)) return initialStream;
  if (state.runId !== null && event.run_id !== state.runId) {
    state = initialStream;
  }
  // 同一 Run 使用单调 seq 去重；相等序号只允许 snapshot 覆盖，因为 run.snapshot 与
  // message.snapshot 可能共享权威边界，普通 delta 重复到达不能二次拼接。
  const snapshot =
    event.type === "run.snapshot" || event.type === "message.snapshot";
  if (event.seq < state.lastSeq || (event.seq === state.lastSeq && !snapshot))
    return state;
  const common = {
    ...state,
    runId: event.run_id,
    lastSeq: Math.max(state.lastSeq, event.seq),
  };
  switch (event.type) {
    case "run.queued":
    case "run.started":
    case "run.cancelling":
      return { ...common, status: text(event.payload.status, event.type) };
    case "message.delta":
      return {
        ...common,
        content: common.content + text(event.payload.delta),
      };
    case "message.snapshot":
    case "run.snapshot": {
      const snapshotStatus = text(event.payload.status, common.status);
      return {
        ...common,
        content: text(event.payload.content),
        status: snapshotStatus,
        error: snapshotStatus === "failed" ? "运行失败" : common.error,
      };
    }
    case "message.completed":
      return {
        ...common,
        content: text(event.payload.content, common.content),
      };
    case "run.completed":
      return { ...common, status: "succeeded" };
    case "run.cancelled":
      return { ...common, status: "cancelled" };
    case "run.failed":
      return {
        ...common,
        status: "failed",
        error: text(event.payload.error_code, "运行失败"),
      };
    default:
      if (import.meta.env["DEV"] === true) {
        console.debug("忽略未知运行事件", {
          type: event.type,
          run_id: event.run_id,
          seq: event.seq,
        });
      }
      return common;
  }
}
