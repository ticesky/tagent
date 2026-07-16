import { createHash, randomBytes } from "node:crypto";
import { SignJWT } from "jose";
import type { AppConfig } from "./config.js";

export const sha256 = (value: string): string =>
  createHash("sha256").update(value).digest("hex");
export const randomToken = (): string => randomBytes(32).toString("base64url");

/** UUIDv7 使用毫秒时间作为高位，既满足跨语言协议，也减少数据库随机主键写放大。 */
export function uuid7(now = Date.now()): string {
  const bytes = randomBytes(16);
  let timestamp = BigInt(now);
  for (let index = 5; index >= 0; index -= 1) {
    bytes[index] = Number(timestamp & 0xffn);
    timestamp >>= 8n;
  }
  bytes[6] = (bytes[6] & 0x0f) | 0x70;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = bytes.toString("hex");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

export async function internalToken(
  config: AppConfig,
  user: { id: string; username: string; role: string },
): Promise<string> {
  return new SignJWT({
    username: user.username,
    role: user.role,
    org_id: "default",
  })
    .setProtectedHeader({ alg: "HS256" })
    .setSubject(user.id)
    .setIssuer("tagent-bff")
    .setAudience("tagent-agent-api")
    .setIssuedAt()
    .setExpirationTime("60s")
    .sign(new TextEncoder().encode(config.internalJwtSecret));
}
