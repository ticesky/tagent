import type { RunEvent } from "./types";

export type StreamAction = RunEvent | { type: "reset" };
export type ToolEventStatus =
  | "requested"
  | "started"
  | "completed"
  | "failed"
  | "approval.required";

export interface ToolEventState {
  toolCallId: string;
  name: string;
  status: ToolEventStatus;
  riskLevel: string;
  argumentsPreview: string;
  resultPreview: string;
  errorCode: string | null;
  message: string | null;
  approvalId: string | null;
}

export interface StreamState {
  runId: string | null;
  status: string;
  content: string;
  lastSeq: number;
  error: string | null;
  toolEvents: ToolEventState[];
}

export const initialStream: StreamState = {
  runId: null,
  status: "idle",
  content: "",
  lastSeq: 0,
  error: null,
  toolEvents: [],
};

function text(value: unknown, fallback = ""): string {
  return typeof value === "string" ? value : fallback;
}

function runErrorMessage(code: string): string {
  switch (code) {
    case "DLP_BLOCKED":
      return "输入内容触发安全阻断";
    case "TOOL_DLP_BLOCKED":
      return "工具结果触发安全阻断";
    case "TOOL_APPROVAL_REQUIRED":
      return "工具需要人工审批";
    case "TOOL_TIMEOUT":
      return "工具执行超时";
    case "TOOL_ARGUMENT_INVALID":
      return "工具参数不合法";
    case "TOOL_NOT_FOUND":
      return "未找到可用工具";
    case "MODEL_TIMEOUT":
      return "模型调用超时";
    case "MODEL_CREDENTIAL_MISSING":
      return "模型凭据缺失";
    case "MODEL_PROVIDER_UNAVAILABLE":
      return "模型 Provider 不可用";
    case "RUN_FAILED":
    case "":
      return "运行失败";
    default:
      return "运行失败";
  }
}

function upsertTool(
  current: ToolEventState[],
  update: ToolEventState,
): ToolEventState[] {
  const index = current.findIndex(
    (item) => item.toolCallId === update.toolCallId,
  );
  if (index < 0) return [...current, update];
  const next = [...current];
  next[index] = { ...next[index], ...update };
  return next;
}

function toolFromPayload(
  payload: Record<string, unknown>,
  status: ToolEventStatus,
): ToolEventState {
  return {
    toolCallId: text(payload["tool_call_id"], text(payload["approval_id"])),
    name: text(payload["name"], "tool"),
    status,
    riskLevel: text(payload["risk_level"], "low"),
    argumentsPreview: text(payload["arguments_preview"]),
    resultPreview: text(payload["result_preview"]),
    errorCode: text(payload["error_code"]) || null,
    message: text(payload["message"], text(payload["reason"])) || null,
    approvalId: text(payload["approval_id"]) || null,
  };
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
        error: runErrorMessage(text(event.payload.error_code)),
      };
    case "tool.requested":
      return {
        ...common,
        toolEvents: upsertTool(
          common.toolEvents,
          toolFromPayload(event.payload, "requested"),
        ),
      };
    case "tool.started":
      return {
        ...common,
        toolEvents: upsertTool(
          common.toolEvents,
          toolFromPayload(event.payload, "started"),
        ),
      };
    case "tool.completed":
      return {
        ...common,
        toolEvents: upsertTool(
          common.toolEvents,
          toolFromPayload(event.payload, "completed"),
        ),
      };
    case "tool.failed":
      return {
        ...common,
        toolEvents: upsertTool(
          common.toolEvents,
          toolFromPayload(event.payload, "failed"),
        ),
      };
    case "approval.required":
      return {
        ...common,
        toolEvents: upsertTool(
          common.toolEvents,
          toolFromPayload(event.payload, "approval.required"),
        ),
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
