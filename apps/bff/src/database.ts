import mysql, { type Pool, type RowDataPacket } from "mysql2/promise";
import type { AppConfig } from "./config.js";

export interface UserRow extends RowDataPacket {
  id: string;
  username: string;
  display_name: string;
  password_hash: string;
  role: "admin" | "user";
  status: "active" | "disabled";
  failed_attempts: number;
  locked_until: Date | null;
}
export interface SessionRow extends RowDataPacket {
  id: string;
  user_id: string;
  csrf_hash: string;
  idle_expires_at: Date;
  absolute_expires_at: Date;
  revoked_at: Date | null;
}

export function createPool(config: AppConfig): Pool {
  return mysql.createPool({ uri: config.databaseUrl, connectionLimit: 10 });
}

export async function ensureSchema(pool: Pool): Promise<void> {
  await pool.query(`CREATE TABLE IF NOT EXISTS users (
    id CHAR(36) PRIMARY KEY, username VARCHAR(100) NOT NULL UNIQUE,
    display_name VARCHAR(100) NOT NULL, password_hash VARCHAR(255) NOT NULL,
    role ENUM('admin','user') NOT NULL, status ENUM('active','disabled') NOT NULL DEFAULT 'active',
    failed_attempts INT NOT NULL DEFAULT 0, locked_until DATETIME(6) NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6)
  ) ENGINE=InnoDB`);
  await pool.query(`CREATE TABLE IF NOT EXISTS sessions (
    id CHAR(64) PRIMARY KEY, user_id CHAR(36) NOT NULL, csrf_hash CHAR(64) NOT NULL,
    idle_expires_at DATETIME(6) NOT NULL, absolute_expires_at DATETIME(6) NOT NULL,
    revoked_at DATETIME(6) NULL, created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    last_seen_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6), INDEX(user_id)
  ) ENGINE=InnoDB`);
  await pool.query(`CREATE TABLE IF NOT EXISTS auth_audit_events (
    id CHAR(36) PRIMARY KEY, user_id CHAR(36) NULL, event_type VARCHAR(50) NOT NULL,
    result VARCHAR(20) NOT NULL, ip_hash CHAR(64) NULL, created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
  ) ENGINE=InnoDB`);
}
