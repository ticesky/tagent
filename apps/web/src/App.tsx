import { FormEvent, useEffect, useReducer, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import * as api from "./api";
import { reduceRun, initialStream } from "./runReducer";
import { consumeRunEvents } from "./sse";
import type { User } from "./types";

export function App() {
  const client = useQueryClient();
  const [user, setUser] = useState<User | null>(null);
  const [authReady, setAuthReady] = useState(false);
  const [selected, setSelected] = useState<string | null>(null);
  const [stream, dispatch] = useReducer(reduceRun, initialStream);
  const [error, setError] = useState("");
  const abort = useRef<AbortController | null>(null);
  const followingRun = useRef<string | null>(null);
  useEffect(() => {
    void api
      .bootstrapCsrf()
      .then(() => api.me())
      .then(setUser)
      .catch(() => undefined)
      .finally(() => setAuthReady(true));
  }, []);
  const threads = useQuery({
    queryKey: ["threads"],
    queryFn: api.listThreads,
    enabled: Boolean(user),
  });
  const messages = useQuery({
    queryKey: ["messages", selected],
    queryFn: () => api.listMessages(selected!),
    enabled: Boolean(user && selected),
  });
  useEffect(() => {
    const active = threads.data?.find(
      (thread) => thread.id === selected,
    )?.active_run_id;
    if (!active || followingRun.current === active) return;
    void follow(active);
  }, [threads.data, selected]);
  async function follow(runId: string) {
    followingRun.current = runId;
    abort.current?.abort();
    const controller = new AbortController();
    abort.current = controller;
    try {
      await consumeRunEvents(
        runId,
        dispatch,
        controller.signal,
        stream.runId === runId ? stream.lastSeq : 0,
      );
    } catch (e) {
      if ((e as Error).message === "AUTH_EXPIRED") {
        api.clearAuthState();
        client.clear();
        setSelected(null);
        setUser(null);
      } else setError("实时连接失败，请稍后重试");
    } finally {
      if (followingRun.current === runId) followingRun.current = null;
      await Promise.all([
        client.invalidateQueries({ queryKey: ["messages", selected] }),
        client.invalidateQueries({ queryKey: ["threads"] }),
      ]);
    }
  }
  if (!authReady) return <main className="center">正在加载…</main>;
  if (!user) return <Login onSuccess={setUser} />;
  async function signOut() {
    abort.current?.abort();
    try {
      await api.logout();
    } finally {
      api.clearAuthState();
      client.clear();
      setSelected(null);
      setUser(null);
    }
  }
  async function newThread() {
    const item = await api.createThread();
    await threads.refetch();
    setSelected(item.id);
  }
  async function send(content: string) {
    if (!selected) return;
    setError("");
    try {
      const run = await api.createRun(selected, content);
      await Promise.all([messages.refetch(), threads.refetch()]);
      await follow(run.id);
    } catch (e) {
      setError(
        (e as Error).message === "RUN_ACTIVE"
          ? "当前会话正在生成，请先停止"
          : "发送失败",
      );
    }
  }
  return (
    <div className="shell">
      <aside>
        <header>
          <strong>Tagent</strong>
          <button onClick={() => void newThread()}>新建会话</button>
        </header>
        <nav>
          {threads.data?.map((t) => (
            <button
              className={selected === t.id ? "active" : ""}
              key={t.id}
              onClick={() => setSelected(t.id)}
            >
              {t.title}
            </button>
          ))}
        </nav>
        <footer>
          <span>{user.display_name}</span>
          <button onClick={() => void signOut()}>退出</button>
        </footer>
      </aside>
      <main className="chat">
        <section className="messages">
          {!selected && <div className="empty">新建或选择一个会话开始交流</div>}
          {messages.data?.map((m) => (
            <article key={m.id} className={m.role}>
              <b>{m.role === "user" ? "你" : "Agent"}</b>
              <p>{m.content || "…"}</p>
            </article>
          ))}
          {stream.runId &&
            !["succeeded", "cancelled", "failed", "idle"].includes(
              stream.status,
            ) && (
              <article className="assistant">
                <b>Agent</b>
                <p>{stream.content || "正在思考…"}</p>
              </article>
            )}
        </section>
        {error && <div className="error">{error}</div>}
        {stream.runId && stream.status !== "idle" && (
          <div className={`run-status ${stream.status}`}>
            {stream.status === "queued" && "等待执行"}
            {stream.status === "running" && "正在生成"}
            {stream.status === "cancelling" && "正在停止"}
            {stream.status === "cancelled" && "已停止"}
            {stream.status === "failed" &&
              `生成失败：${stream.error ?? "请重试"}`}
          </div>
        )}
        <Composer
          disabled={
            !selected ||
            ["queued", "running", "cancelling"].includes(stream.status)
          }
          onSend={send}
          onStop={() => stream.runId && void api.cancelRun(stream.runId)}
        />
      </main>
    </div>
  );
}
function Login({ onSuccess }: { onSuccess: (user: User) => void }) {
  const [error, setError] = useState("");
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const username = form.get("username");
    const password = form.get("password");
    try {
      onSuccess(
        await api.login(
          typeof username === "string" ? username : "",
          typeof password === "string" ? password : "",
        ),
      );
    } catch (cause) {
      setError(
        cause instanceof Error && cause.message === "RATE_LIMITED"
          ? "登录失败次数过多，请15分钟后重试"
          : "用户名或密码错误",
      );
    }
  }
  return (
    <main className="center">
      <form className="login" onSubmit={(e) => void submit(e)}>
        <h1>Tagent</h1>
        <p>登录后使用企业通用 Agent</p>
        <label>
          用户名
          <input name="username" required autoComplete="username" />
        </label>
        <label>
          密码
          <input
            name="password"
            type="password"
            required
            autoComplete="current-password"
          />
        </label>
        {error && <div className="error">{error}</div>}
        <button type="submit">登录</button>
      </form>
    </main>
  );
}
function Composer({
  disabled,
  onSend,
  onStop,
}: {
  disabled: boolean;
  onSend: (value: string) => Promise<void>;
  onStop: () => void;
}) {
  const [value, setValue] = useState("");
  return (
    <form
      className="composer"
      onSubmit={(e) => {
        e.preventDefault();
        const text = value.trim();
        if (text) {
          setValue("");
          void onSend(text);
        }
      }}
    >
      <textarea
        value={value}
        onChange={(e) => setValue(e.target.value)}
        placeholder="输入消息…"
        disabled={disabled}
      />
      {disabled ? (
        <button type="button" onClick={onStop}>
          停止生成
        </button>
      ) : (
        <button type="submit">发送</button>
      )}
    </form>
  );
}
