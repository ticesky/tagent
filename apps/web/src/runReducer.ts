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

export interface SkillEventState {
  skillKey: string;
  scope: string;
  name: string;
  version: string;
  status: "matched" | "failed";
  reason: string | null;
  errorCode: string | null;
  message: string | null;
}

export interface HistoryHitState {
  messageId: string;
  threadId: string;
  runId: string;
  sequence: number;
  role: string;
  sourceType: string;
  score: number;
  snippet: string;
  contentHash: string;
  filterReasons: string[];
  selected: boolean;
}

export interface HistoryEventState {
  injectedCount: number;
  hits: HistoryHitState[];
}

export interface StreamState {
  runId: string | null;
  status: string;
  content: string;
  lastSeq: number;
  error: string | null;
  toolEvents: ToolEventState[];
  skillEvents: SkillEventState[];
  historyEvents: HistoryEventState[];
}

export const initialStream: StreamState = {
  runId: null,
  status: "idle",
  content: "",
  lastSeq: 0,
  error: null,
  toolEvents: [],
  skillEvents: [],
  historyEvents: [],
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
    case "MEMORY_DLP_BLOCKED":
      return "记忆内容触发安全阻断";
    case "TOOL_APPROVAL_REQUIRED":
      return "工具需要人工审批";
    case "TOOL_TIMEOUT":
      return "工具执行超时";
    case "TOOL_ARGUMENT_INVALID":
      return "工具参数不合法";
    case "TOOL_NOT_FOUND":
      return "未找到可用工具";
    case "MCP_CONFIG_INVALID":
      return "MCP 配置不合法";
    case "MCP_SERVER_NOT_FOUND":
      return "未找到 MCP Server";
    case "MCP_TIMEOUT":
      return "MCP 工具调用超时";
    case "MCP_CONNECTION_FAILED":
      return "MCP 连接失败";
    case "MCP_PROTOCOL_ERROR":
      return "MCP 协议错误";
    case "MCP_HTTP_ERROR":
      return "MCP HTTP 调用失败";
    case "MCP_HTTP_FORBIDDEN":
      return "MCP 默认要求 HTTPS";
    case "MCP_PRIVATE_HOST_BLOCKED":
    case "MCP_METADATA_BLOCKED":
      return "MCP 地址触发 SSRF 防护";
    case "MCP_CIRCUIT_OPEN":
      return "MCP 服务暂时熔断";
    case "MCP_HOST_NOT_ALLOWED":
      return "MCP 地址不在白名单内";
    case "MCP_TOOL_FAILED":
    case "MCP_TOOL_INVALID":
      return "MCP 工具调用失败";
    case "SKILL_LOAD_FAILED":
      return "Skill 加载失败";
    case "SKILL_DLP_BLOCKED":
      return "Skill 内容触发安全阻断";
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

function upsertSkill(
  current: SkillEventState[],
  update: SkillEventState,
): SkillEventState[] {
  const index = current.findIndex(
    (item) => item.scope === update.scope && item.skillKey === update.skillKey,
  );
  if (index < 0) return [...current, update];
  const next = [...current];
  next[index] = { ...next[index], ...update };
  return next;
}

function skillFromPayload(
  payload: Record<string, unknown>,
  status: "matched" | "failed",
): SkillEventState {
  const skillKey = text(payload["skill_key"], "unknown");
  return {
    skillKey,
    scope: text(payload["scope"], "system"),
    name: text(payload["name"], skillKey),
    version: text(payload["version"], ""),
    status,
    reason: text(payload["reason"]) || null,
    errorCode: text(payload["error_code"]) || null,
    message: text(payload["message"]) || null,
  };
}

function historyHitFromPayload(payload: Record<string, unknown>): HistoryHitState {
  return {
    messageId: text(payload["message_id"], "unknown"),
    threadId: text(payload["thread_id"], ""),
    runId: text(payload["run_id"], ""),
    sequence: Number(payload["sequence"] ?? 0),
    role: text(payload["role"], "assistant"),
    sourceType: text(payload["source_type"], "reference"),
    score: Number(payload["score"] ?? 0),
    snippet: text(payload["snippet"]),
    contentHash: text(payload["content_hash"]),
    filterReasons: Array.isArray(payload["filter_reasons"])
      ? payload["filter_reasons"].flatMap((item) =>
          typeof item === "string" ? [item] : [],
        )
      : [],
    selected: Boolean(payload["selected"]),
  };
}

function historyFromPayload(payload: Record<string, unknown>): HistoryEventState {
  return {
    injectedCount: Number(payload["injected_count"] ?? 0),
    hits: Array.isArray(payload["hits"])
      ? payload["hits"].flatMap((item) =>
          item && typeof item === "object"
            ? [historyHitFromPayload(item as Record<string, unknown>)]
            : [],
        )
      : [],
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
    case "skill.matched":
      return {
        ...common,
        skillEvents: upsertSkill(
          common.skillEvents,
          skillFromPayload(event.payload, "matched"),
        ),
      };
    case "skill.failed":
      return {
        ...common,
        skillEvents: upsertSkill(
          common.skillEvents,
          skillFromPayload(event.payload, "failed"),
        ),
      };
    case "history.retrieved":
      return {
        ...common,
        historyEvents: [...common.historyEvents, historyFromPayload(event.payload)],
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
