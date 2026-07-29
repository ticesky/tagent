import { StrictMode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App, resetBootstrapAuthState } from "../src/App";
import * as api from "../src/api";
import * as sse from "../src/sse";
import type { Thread, User } from "../src/types";

vi.mock("../src/api", () => ({
  bootstrapCsrf: vi.fn(),
  cancelRun: vi.fn(),
  clearAuthState: vi.fn(),
  createRun: vi.fn(),
  createThread: vi.fn(),
  getRun: vi.fn(),
  listMessages: vi.fn(),
  listThreads: vi.fn(),
  login: vi.fn(),
  logout: vi.fn(),
  me: vi.fn(),
}));

vi.mock("../src/sse", () => ({
  consumeRunEvents: vi.fn(() => new Promise<void>(() => {})),
}));

const mockedApi = vi.mocked(api);
const mockedSse = vi.mocked(sse);

function renderApp(): QueryClient {
  const client = new QueryClient({
    defaultOptions: {
      queries: {
        retry: false,
      },
    },
  });
  render(
    <StrictMode>
      <QueryClientProvider client={client}>
        <App />
      </QueryClientProvider>
    </StrictMode>,
  );
  return client;
}

afterEach(() => {
  resetBootstrapAuthState();
  vi.clearAllMocks();
});

describe("App", () => {
  it("已登录刷新后会重新获取CSRF并恢复活动会话", async () => {
    const user: User = {
      id: "user-1",
      username: "admin",
      display_name: "管理员",
      role: "admin",
    };
    const threads: Thread[] = [
      {
        id: "thread-old",
        title: "普通会话",
        active_run_id: null,
        created_at: "2026-07-29T08:00:00Z",
        updated_at: "2026-07-29T08:00:00Z",
      },
      {
        id: "thread-active",
        title: "活动会话",
        active_run_id: "run-active",
        created_at: "2026-07-29T08:01:00Z",
        updated_at: "2026-07-29T08:01:00Z",
      },
    ];
    mockedApi.me.mockResolvedValue(user);
    mockedApi.bootstrapCsrf.mockResolvedValue("csrf-token");
    mockedApi.listThreads.mockResolvedValue(threads);
    mockedApi.listMessages.mockResolvedValue([
      {
        id: "msg-1",
        thread_id: "thread-active",
        role: "user",
        content: "你好",
        status: "completed",
        created_at: "2026-07-29T08:01:05Z",
      },
    ]);

    renderApp();

    await waitFor(() => expect(mockedApi.me).toHaveBeenCalledTimes(1));
    await waitFor(() =>
      expect(mockedApi.bootstrapCsrf).toHaveBeenCalledTimes(1),
    );
    await waitFor(() =>
      expect(mockedApi.listMessages).toHaveBeenCalledWith("thread-active"),
    );
    expect(screen.getByRole("button", { name: "活动会话" })).toHaveClass(
      "active",
    );
    await waitFor(() =>
      expect(mockedSse.consumeRunEvents).toHaveBeenCalledWith(
        "run-active",
        expect.any(Function),
        expect.any(AbortSignal),
        0,
      ),
    );
  });

  it("未登录时不会提前获取CSRF或业务列表", async () => {
    mockedApi.me.mockRejectedValue(new Error("SESSION_EXPIRED"));

    renderApp();

    await screen.findByRole("button", { name: "登录" });
    expect(mockedApi.bootstrapCsrf).not.toHaveBeenCalled();
    expect(mockedApi.listThreads).not.toHaveBeenCalled();
    expect(mockedApi.listMessages).not.toHaveBeenCalled();
  });
});
