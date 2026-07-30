import { z } from "zod";

/**
 * 事件信封保持稳定，后续新增工具、Skill 与审批事件时只扩展 type 和 payload，
 * 避免破坏既有客户端的游标、去重和恢复逻辑。
 */
export const eventEnvelopeSchema = z.object({
  id: z.string().min(1),
  seq: z.number().int().nonnegative(),
  schema_version: z.literal("1.0"),
  type: z.string().min(1),
  run_id: z.string().min(1),
  thread_id: z.string().min(1),
  occurred_at: z.iso.datetime({ offset: true }),
  payload: z.record(z.string(), z.unknown()),
});

export type EventEnvelope = z.infer<typeof eventEnvelopeSchema>;

export const knownEventTypes = [
  "run.queued",
  "run.started",
  "run.cancelling",
  "run.cancelled",
  "run.failed",
  "run.completed",
  "run.snapshot",
  "message.delta",
  "message.snapshot",
  "message.completed",
  "tool.requested",
  "tool.started",
  "tool.completed",
  "tool.failed",
  "approval.required",
  "skill.matched",
  "skill.failed",
  "history.retrieved",
] as const;

/** 后续模块预留的子事件命名空间；当前客户端要认识主事件，也要安全忽略未知子类型。 */
export const reservedEventPrefixes = [
  "plan.",
  "step.",
  "skill.",
  "tool.",
  "approval.",
  "history.",
] as const;

export type KnownEventType = (typeof knownEventTypes)[number];

export function isKnownEventType(value: string): value is KnownEventType {
  return (knownEventTypes as readonly string[]).includes(value);
}

export const runSnapshotPayloadSchema = z.object({
  status: z.enum([
    "queued",
    "running",
    "cancelling",
    "cancelled",
    "failed",
    "succeeded",
  ]),
  content: z.string(),
  last_seq: z.number().int().nonnegative(),
});

export const runStatusPayloadSchema = z.object({
  status: z.enum([
    "queued",
    "running",
    "cancelling",
    "cancelled",
    "failed",
    "succeeded",
  ]),
  error_code: z.string().optional(),
  rule_id: z.string().optional(),
});

export const messageDeltaPayloadSchema = z.object({
  message_id: z.string().min(1),
  delta: z.string(),
});

export const messageSnapshotPayloadSchema = z.object({
  message_id: z.string().min(1),
  content: z.string(),
  status: z.enum(["streaming", "completed", "cancelled", "failed"]),
  last_seq: z.number().int().nonnegative().optional(),
});

export const messageCompletedPayloadSchema = z.object({
  message_id: z.string().min(1),
  content: z.string(),
});

export const toolRequestedPayloadSchema = z.object({
  tool_call_id: z.string().min(1),
  name: z.string().min(1),
  status: z.literal("requested"),
  risk_level: z.enum(["low", "medium", "high"]),
  arguments_preview: z.string(),
});

export const toolStartedPayloadSchema = z.object({
  tool_call_id: z.string().min(1),
  name: z.string().min(1),
  status: z.literal("started"),
  risk_level: z.enum(["low", "medium", "high"]),
  arguments_preview: z.string(),
});

export const toolCompletedPayloadSchema = z.object({
  tool_call_id: z.string().min(1),
  name: z.string().min(1),
  status: z.literal("completed"),
  risk_level: z.enum(["low", "medium", "high"]),
  result_preview: z.string(),
});

export const toolFailedPayloadSchema = z.object({
  tool_call_id: z.string().min(1),
  name: z.string().min(1),
  status: z.literal("failed"),
  risk_level: z.enum(["low", "medium", "high"]),
  error_code: z.string().min(1),
  message: z.string().min(1),
});

export const approvalRequiredPayloadSchema = z.object({
  approval_id: z.string().min(1),
  tool_call_id: z.string().min(1),
  name: z.string().min(1),
  status: z.literal("approval.required"),
  risk_level: z.enum(["low", "medium", "high"]),
  reason: z.string().min(1),
  arguments_preview: z.string(),
});

export const skillMatchedPayloadSchema = z.object({
  skill_key: z.string().min(1),
  scope: z.enum(["system", "org", "user"]),
  name: z.string().min(1),
  version: z.string().min(1),
  reason: z.enum(["explicit", "always_on", "keyword"]),
  status: z.literal("matched"),
  content_hash: z.string().min(1),
});

export const skillFailedPayloadSchema = z.object({
  skill_key: z.string().min(1).optional(),
  scope: z.enum(["system", "org", "user"]).optional(),
  version: z.string().min(1).optional(),
  status: z.literal("failed"),
  error_code: z.string().min(1),
  rule_id: z.string().optional(),
  content_hash: z.string().optional(),
  message: z.string().min(1),
});

export const historyRetrievedHitSchema = z.object({
  message_id: z.string().min(1),
  thread_id: z.string().min(1),
  run_id: z.string().min(1),
  sequence: z.number().int().nonnegative(),
  role: z.string().min(1),
  source_type: z.string().min(1),
  score: z.number().int(),
  snippet: z.string(),
  content_hash: z.string().min(1),
  filter_reasons: z.array(z.string()),
  selected: z.boolean(),
});

export const historyRetrievedPayloadSchema = z.object({
  injected_count: z.number().int().nonnegative(),
  hits: z.array(historyRetrievedHitSchema),
});
