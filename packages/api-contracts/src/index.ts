export type Role = "admin" | "user";
export type RunStatus =
  | "queued"
  | "running"
  | "cancelling"
  | "cancelled"
  | "failed"
  | "succeeded";

export interface CurrentUser {
  id: string;
  username: string;
  role: Role;
}

export interface ThreadSummary {
  id: string;
  title: string;
  active_run_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface Message {
  id: string;
  thread_id: string;
  role: "user" | "assistant";
  content: string;
  status: "completed" | "streaming" | "cancelled" | "failed";
  created_at: string;
}

export interface Run {
  id: string;
  thread_id: string;
  status: RunStatus;
  last_seq: number;
  error_code: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface CreateRunRequest {
  client_message_id: string;
  content: string;
}

export interface CreateThreadRequest {
  title?: string;
}

export interface LoginRequest {
  username: string;
  password: string;
}

export interface LoginResponse {
  user: CurrentUser;
  csrf_token: string;
}

export interface CsrfResponse {
  csrf_token: string;
}

export interface ApiError {
  code?: string;
  message?: string;
  detail?: string | { code: string; run_id?: string };
}
