import type {
  HistoryRetrievalRecord,
  McpServer,
  McpServerTestResult,
  MemoryItem,
  Message,
  Run,
  SkillPackage,
  Thread,
  User,
} from "./types";

let csrfToken = "";
export const setCsrf = (value: string): void => {
  csrfToken = value;
};

function uuid7(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  let timestamp = BigInt(Date.now());
  for (let index = 5; index >= 0; index -= 1) {
    bytes[index] = Number(timestamp & 0xffn);
    timestamp >>= 8n;
  }
  bytes[6] = (bytes[6] & 0x0f) | 0x70;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, (value) =>
    value.toString(16).padStart(2, "0"),
  ).join("");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const hasBody = init.body !== undefined && init.body !== null;
  const response = await fetch(`/api/v1${path}`, {
    ...init,
    credentials: "include",
    headers: {
      ...(hasBody ? { "content-type": "application/json" } : {}),
      ...(csrfToken ? { "x-csrf-token": csrfToken } : {}),
      ...init.headers,
    },
  });
  if (response.status === 401) throw new Error("AUTH_EXPIRED");
  if (response.status === 429) throw new Error("RATE_LIMITED");
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as {
      detail?: string | { code?: string };
    };
    throw new Error(
      typeof body.detail === "object"
        ? (body.detail.code ?? "REQUEST_FAILED")
      : (body.detail ?? "REQUEST_FAILED"),
    );
  }
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}
export async function bootstrapCsrf(): Promise<string> {
  const result = await request<{ csrf_token: string }>("/auth/csrf");
  setCsrf(result.csrf_token);
  return result.csrf_token;
}
export const login = async (
  username: string,
  password: string,
): Promise<User> => {
  // 每次登录前刷新双提交Token，页面长时间停留也不会复用陈旧种子。
  await bootstrapCsrf();
  const result = await request<{ user: User; csrf_token: string }>(
    "/auth/login",
    {
      method: "POST",
      body: JSON.stringify({ username, password }),
    },
  );
  setCsrf(result.csrf_token);
  return result.user;
};
export const me = () => request<User>("/auth/me");
export const logout = () =>
  request<{ ok: boolean }>("/auth/logout", { method: "POST" });
export const listThreads = () => request<Thread[]>("/threads");
export const createThread = () =>
  request<Thread>("/threads", {
    method: "POST",
    body: JSON.stringify({ title: "新会话" }),
  });
export const listMessages = (id: string) =>
  request<Message[]>(`/threads/${id}/messages`);
export const createRun = (id: string, content: string) =>
  request<Run>(`/threads/${id}/runs`, {
    method: "POST",
    headers: { "Idempotency-Key": uuid7() },
    body: JSON.stringify({ client_message_id: uuid7(), content }),
  });
export const getRun = (id: string) => request<Run>(`/runs/${id}`);
export const getRunHistoryRetrievals = (id: string) =>
  request<HistoryRetrievalRecord[]>(`/runs/${id}/history-retrievals`);
export const cancelRun = (id: string) =>
  request<Run>(`/runs/${id}/cancel`, { method: "POST" });
export const listMemories = () => request<MemoryItem[]>("/memories");
export const createMemory = (content: string, memoryType = "fact") =>
  request<MemoryItem>("/memories", {
    method: "POST",
    body: JSON.stringify({ content, memory_type: memoryType }),
  });
export const updateMemory = (
  id: string,
  body: { content?: string; memory_type?: string; status?: string },
) =>
  request<MemoryItem>(`/memories/${id}`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
export const deleteMemory = (id: string) =>
  request<void>(`/memories/${id}`, { method: "DELETE" });
export const listSkills = () => request<SkillPackage[]>("/skills");
export const createSkill = (body: {
  scope: "system" | "org" | "user";
  skill_key: string;
  name: string;
  content: string;
  trigger_keywords: string[];
}) =>
  request<SkillPackage>("/skills", {
    method: "POST",
    body: JSON.stringify(body),
  });
export const updateSkill = (
  id: string,
  body: Partial<{
    name: string;
    description: string;
    trigger_keywords: string[];
    always_on: boolean;
    content: string;
    status: string;
  }>,
) =>
  request<SkillPackage>(`/skills/${id}`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
export const validateSkill = (id: string) =>
  request<{ ok: boolean; errors: string[] }>(`/skills/${id}/validate`, {
    method: "POST",
  });
export const enableSkill = (id: string) =>
  request<SkillPackage>(`/skills/${id}/enable`, { method: "POST" });
export const disableSkill = (id: string) =>
  request<SkillPackage>(`/skills/${id}/disable`, { method: "POST" });
export const listMcpServers = () =>
  request<McpServer[]>("/admin/mcp/servers");
export const createMcpServer = (body: {
  name: string;
  transport: "stdio" | "streamable_http";
  command?: string;
  args?: string[];
  url?: string;
  headers?: Record<string, string>;
  credential_headers?: Record<string, string>;
  risk_level: "low" | "medium" | "high";
  status: string;
  allow_http?: boolean;
  allow_private_hosts?: boolean;
}) =>
  request<McpServer>("/admin/mcp/servers", {
    method: "POST",
    body: JSON.stringify(body),
  });
export const updateMcpServer = (
  id: string,
  body: Partial<{
    command: string;
    args: string[];
    url: string;
    headers: Record<string, string>;
    credential_headers: Record<string, string>;
    risk_level: "low" | "medium" | "high";
    status: string;
    allow_http: boolean;
    allow_private_hosts: boolean;
  }>,
) =>
  request<McpServer>(`/admin/mcp/servers/${id}`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
export const testMcpServer = (id: string) =>
  request<McpServerTestResult>(`/admin/mcp/servers/${id}/test`, {
    method: "POST",
  });
export const clearAuthState = (): void => {
  csrfToken = "";
};
