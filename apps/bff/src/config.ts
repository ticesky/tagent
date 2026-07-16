export interface AppConfig {
  port: number;
  databaseUrl: string;
  agentApiUrl: string;
  sessionSecret: string;
  internalJwtSecret: string;
  cookieSecure: boolean;
  allowedOrigins: Set<string>;
  sessionIdleHours: number;
  sessionAbsoluteDays: number;
  authLockAttempts: number;
  authLockMinutes: number;
}

function required(name: string, fallback?: string): string {
  const value = process.env[name] ?? fallback;
  if (!value) throw new Error(`缺少配置：${name}`);
  return value;
}

export function loadConfig(): AppConfig {
  const sessionSecret = required(
    "SESSION_SECRET",
    "development-session-secret-change-me",
  );
  const internalJwtSecret = required(
    "INTERNAL_JWT_SECRET",
    "development-internal-jwt-secret-change-me",
  );
  if (sessionSecret.length < 32 || internalJwtSecret.length < 32) {
    throw new Error("SESSION_SECRET 与 INTERNAL_JWT_SECRET 至少需要32个字符");
  }
  const sessionIdleHours = Number(process.env.SESSION_IDLE_HOURS ?? 12);
  const sessionAbsoluteDays = Number(process.env.SESSION_ABSOLUTE_DAYS ?? 7);
  const authLockAttempts = Number(process.env.AUTH_LOCK_ATTEMPTS ?? 5);
  const authLockMinutes = Number(process.env.AUTH_LOCK_MINUTES ?? 15);
  for (const [name, value] of Object.entries({
    sessionIdleHours,
    sessionAbsoluteDays,
    authLockAttempts,
    authLockMinutes,
  })) {
    if (!Number.isSafeInteger(value) || value <= 0)
      throw new Error(`配置 ${name} 必须是正整数`);
  }
  const port = Number(process.env.PORT ?? 3000);
  if (!Number.isSafeInteger(port) || port < 1 || port > 65_535)
    throw new Error("PORT 必须是有效端口");
  const allowedOrigins = new Set(
    (process.env.ALLOWED_ORIGINS ?? "http://localhost:8080")
      .split(",")
      .map((value) => value.trim())
      .filter(Boolean),
  );
  return {
    port,
    databaseUrl: required(
      "PLATFORM_DATABASE_URL",
      "mysql://tagent:tagent-dev-password@localhost:3306/platform",
    ),
    agentApiUrl: required("AGENT_API_URL", "http://localhost:8000"),
    sessionSecret,
    internalJwtSecret,
    cookieSecure: process.env.COOKIE_SECURE === "true",
    allowedOrigins,
    sessionIdleHours,
    sessionAbsoluteDays,
    authLockAttempts,
    authLockMinutes,
  };
}
