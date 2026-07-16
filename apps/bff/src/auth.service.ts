import {
  HttpException,
  HttpStatus,
  Inject,
  Injectable,
  UnauthorizedException,
} from "@nestjs/common";
import argon2 from "argon2";
import type { Pool } from "mysql2/promise";
import type { AppConfig } from "./config.js";
import type { SessionRow, UserRow } from "./database.js";
import { randomToken, sha256, uuid7 } from "./security.js";
import { CONFIG, POOL } from "./tokens.js";

export interface AuthUser {
  id: string;
  username: string;
  display_name: string;
  role: "admin" | "user";
}

@Injectable()
export class AuthService {
  constructor(
    @Inject(POOL) private readonly pool: Pool,
    @Inject(CONFIG) private readonly config: AppConfig,
  ) {}

  async login(
    username: string,
    password: string,
  ): Promise<{ user: AuthUser; session: string; csrf: string }> {
    const normalized = username.trim().toLowerCase();
    const [rows] = await this.pool.query<UserRow[]>(
      "SELECT * FROM users WHERE username=? LIMIT 1",
      [normalized],
    );
    const user = rows[0];
    if (user?.locked_until && user.locked_until > new Date()) {
      await this.audit(user.id, "login", "locked");
      throw new HttpException(
        "登录失败次数过多，请15分钟后重试",
        HttpStatus.TOO_MANY_REQUESTS,
      );
    }
    if (!user || user.status !== "active") {
      await this.audit(user?.id, "login", "denied");
      throw new UnauthorizedException("用户名或密码错误");
    }
    const valid = await argon2.verify(user.password_hash, password);
    if (!valid) {
      // 失败计数与锁定在数据库内原子推进，避免多个并发请求绕过阈值。
      await this.pool.query(
        `UPDATE users SET failed_attempts=failed_attempts+1,
        locked_until=IF(failed_attempts+1>=?, DATE_ADD(UTC_TIMESTAMP(6), INTERVAL ${this.config.authLockMinutes} MINUTE), locked_until)
        WHERE id=?`,
        [this.config.authLockAttempts, user.id],
      );
      await this.audit(user.id, "login", "denied");
      throw new UnauthorizedException("用户名或密码错误");
    }
    await this.pool.query(
      "UPDATE users SET failed_attempts=0, locked_until=NULL WHERE id=?",
      [user.id],
    );
    const session = randomToken();
    const csrf = randomToken();
    await this.pool.query(
      `INSERT INTO sessions
      (id,user_id,csrf_hash,idle_expires_at,absolute_expires_at) VALUES (?,?,?,DATE_ADD(UTC_TIMESTAMP(6),INTERVAL ${this.config.sessionIdleHours} HOUR),DATE_ADD(UTC_TIMESTAMP(6),INTERVAL ${this.config.sessionAbsoluteDays} DAY))`,
      [sha256(session), user.id, sha256(csrf)],
    );
    await this.audit(user.id, "login", "success");
    return { user: this.publicUser(user), session, csrf };
  }

  async authenticate(
    sessionToken: string | undefined,
  ): Promise<{ user: AuthUser; session: SessionRow }> {
    if (!sessionToken) throw new UnauthorizedException("登录已失效");
    const [sessions] = await this.pool.query<SessionRow[]>(
      `SELECT * FROM sessions WHERE id=? AND revoked_at IS NULL
      AND idle_expires_at>UTC_TIMESTAMP(6) AND absolute_expires_at>UTC_TIMESTAMP(6)`,
      [sha256(sessionToken)],
    );
    const session = sessions[0];
    if (!session) throw new UnauthorizedException("登录已失效");
    const [users] = await this.pool.query<UserRow[]>(
      "SELECT * FROM users WHERE id=? AND status='active'",
      [session.user_id],
    );
    const user = users[0];
    if (!user) throw new UnauthorizedException("登录已失效");
    await this.pool.query(
      `UPDATE sessions SET last_seen_at=UTC_TIMESTAMP(6),
      idle_expires_at=LEAST(DATE_ADD(UTC_TIMESTAMP(6),INTERVAL ${this.config.sessionIdleHours} HOUR),absolute_expires_at) WHERE id=?`,
      [session.id],
    );
    return { user: this.publicUser(user), session };
  }

  async revoke(sessionToken: string | undefined): Promise<void> {
    if (sessionToken)
      await this.pool.query(
        "UPDATE sessions SET revoked_at=UTC_TIMESTAMP(6) WHERE id=?",
        [sha256(sessionToken)],
      );
  }

  async rotateCsrf(session: SessionRow): Promise<string> {
    const token = randomToken();
    await this.pool.query("UPDATE sessions SET csrf_hash=? WHERE id=?", [
      sha256(token),
      session.id,
    ]);
    return token;
  }

  verifyCsrf(session: SessionRow, token: string | undefined): boolean {
    return Boolean(token) && sha256(token!) === session.csrf_hash;
  }

  private publicUser(user: UserRow): AuthUser {
    return {
      id: user.id,
      username: user.username,
      display_name: user.display_name,
      role: user.role,
    };
  }

  async createUser(
    username: string,
    password: string,
    role: "admin" | "user",
  ): Promise<string> {
    const id = uuid7();
    const hash = await argon2.hash(password, {
      type: argon2.argon2id,
      memoryCost: 65536,
      timeCost: 3,
      parallelism: 1,
    });
    await this.pool.query(
      "INSERT INTO users (id,username,display_name,password_hash,role) VALUES (?,?,?,?,?)",
      [id, username.trim().toLowerCase(), username.trim(), hash, role],
    );
    return id;
  }

  private async audit(
    userId: string | undefined,
    eventType: string,
    result: string,
  ): Promise<void> {
    await this.pool.query(
      "INSERT INTO auth_audit_events (id,user_id,event_type,result) VALUES (?,?,?,?)",
      [uuid7(), userId ?? null, eventType, result],
    );
  }
}
