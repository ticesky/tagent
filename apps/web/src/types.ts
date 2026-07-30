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

export interface HistoryRetrievalHit {
  message_id: string;
  thread_id: string;
  run_id: string;
  sequence: number;
  role: string;
  source_type: string;
  score: number;
  snippet: string;
  content_hash: string;
  filter_reasons: string[];
  selected: boolean;
}

export interface HistoryRetrievalRecord {
  id: string;
  run_id: string;
  thread_id: string;
  query_hash: string;
  query_preview: string;
  trigger_reason: string;
  candidate_count: number;
  injected_count: number;
  hits: HistoryRetrievalHit[];
  created_at: string;
}

export interface MemoryItem {
  id: string;
  content: string;
  memory_type: string;
  status: string;
  confidence: number;
  source_run_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface SkillPackage {
  id: string;
  scope: "system" | "org" | "user";
  org_id: string | null;
  user_id: string | null;
  skill_key: string;
  version: string;
  name: string;
  description: string;
  status: string;
  trigger_keywords: string[];
  always_on: boolean;
  content: string;
  content_sha256: string;
  created_at: string;
  updated_at: string;
}

export interface McpServer {
  id: string;
  name: string;
  transport: "stdio" | "streamable_http";
  command: string | null;
  args: string[];
  cwd: string | null;
  env: Record<string, string>;
  inherit_env: boolean;
  url: string | null;
  headers: Record<string, string>;
  credential_header_names: string[];
  credential_env_names: string[];
  risk_level: "low" | "medium" | "high";
  status: string;
  allow_http: boolean;
  allow_private_hosts: boolean;
  allowed_hosts: string[];
  created_at: string;
  updated_at: string;
}

export interface McpServerTestResult {
  ok: boolean;
  tools: Array<{ name: string; description: string; input_schema: object }>;
  error_code: string | null;
  message: string | null;
}
