import { describe, expect, it } from "vitest";
import { decodeJwt } from "jose";
import type { AppConfig } from "../src/config.js";
import { internalToken, randomToken, sha256, uuid7 } from "../src/security.js";

describe("BFF安全工具", () => {
  it("随机令牌每次不同且只保存摘要", () => {
    const first = randomToken();
    const second = randomToken();
    expect(first).not.toBe(second);
    expect(sha256(first)).toHaveLength(64);
    expect(sha256(first)).not.toContain(first);
  });

  it("生成协议要求的UUIDv7", () => {
    const value = uuid7(1_700_000_000_000);
    expect(value).toMatch(
      /^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/,
    );
  });

  it("内部 JWT 只签发60秒并携带用户身份", async () => {
    const config = { internalJwtSecret: "j".repeat(32) } as AppConfig;
    const token = await internalToken(config, {
      id: "user-1",
      username: "admin",
      role: "admin",
    });
    const claims = decodeJwt(token);
    expect(claims.sub).toBe("user-1");
    expect((claims.exp ?? 0) - (claims.iat ?? 0)).toBe(60);
  });
});
