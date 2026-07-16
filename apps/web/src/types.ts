export interface User {
  id: string;
  username: string;
  display_name: string;
  role: "admin" | "user";
}
export interface Thread {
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
  status: string;
  created_at: string;
}
export interface Run {
  id: string;
  thread_id: string;
  status: string;
  last_seq: number;
  error_code: string | null;
}
export interface RunEvent {
  id: string;
  seq: number;
  schema_version: "1.0";
  type: string;
  run_id: string;
  thread_id: string;
  payload: Record<string, unknown>;
}
