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
] as const;

/** 后续模块预留的命名空间；当前客户端只做调试记录并安全忽略。 */
export const reservedEventPrefixes = [
  "plan.",
  "step.",
  "skill.",
  "tool.",
  "approval.",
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
