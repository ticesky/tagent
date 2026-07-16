import argon2 from "argon2";
import type { Pool, QueryResult } from "mysql2/promise";
import { describe, expect, it, vi } from "vitest";
import { AuthService } from "../src/auth.service.js";
import type { AppConfig } from "../src/config.js";

const config: AppConfig = {
  port: 3000,
  databaseUrl: "mysql://test",
  agentApiUrl: "http://agent-api",
  sessionSecret: "s".repeat(32),
  internalJwtSecret: "j".repeat(32),
  cookieSecure: false,
  allowedOrigins: new Set(["http://localhost:8080"]),
  sessionIdleHours: 12,
  sessionAbsoluteDays: 7,
  authLockAttempts: 5,
  authLockMinutes: 15,
};

describe("认证服务", () => {
  it("密码错误时原子增加失败次数并使用配置的锁定阈值", async () => {
    const query = vi
      .fn()
      .mockResolvedValueOnce([
        [
          {
            id: "user-1",
            username: "admin",
            display_name: "管理员",
            password_hash: await argon2.hash("correct-password"),
            role: "admin",
            status: "active",
            failed_attempts: 4,
            locked_until: null,
          },
        ],
      ] as unknown as QueryResult)
      .mockResolvedValue([{}, []] as unknown as QueryResult);
    const pool = { query } as unknown as Pool;
    const service = new AuthService(pool, config);

    await expect(service.login("admin", "wrong-password")).rejects.toThrow(
      "用户名或密码错误",
    );

    expect(String(query.mock.calls[1]?.[0])).toContain("failed_attempts+1>=?");
    expect(query.mock.calls[1]?.[1]).toEqual([5, "user-1"]);
  });

  it("缺少 CSRF 时拒绝请求", () => {
    const service = new AuthService({} as Pool, config);
    const session = { csrf_hash: "unused" } as never;
    expect(service.verifyCsrf(session, undefined)).toBe(false);
  });
});
