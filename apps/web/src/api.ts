import type { Message, Run, Thread, User } from "./types";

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
export const cancelRun = (id: string) =>
  request<Run>(`/runs/${id}/cancel`, { method: "POST" });
export const clearAuthState = (): void => {
  csrfToken = "";
};
