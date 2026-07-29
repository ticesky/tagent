import { FormEvent, useEffect, useReducer, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import * as api from "./api";
import { reduceRun, initialStream } from "./runReducer";
import type { SkillEventState, ToolEventState } from "./runReducer";
import { consumeRunEvents } from "./sse";
import type { User } from "./types";

let initialAuthCheck: Promise<User | null> | null = null;

export function resetBootstrapAuthState(): void {
  initialAuthCheck = null;
}

function bootstrapAuth(): Promise<User | null> {
  // 开发模式下 React StrictMode 会重复执行初始化 effect；
  // 用模块级 Promise 合并请求，避免未登录页面出现两组 /me 探测。
  initialAuthCheck ??= api
    .me()
    .then(async (currentUser) => {
      // 刷新页面后 CSRF 只存在浏览器内存中；已登录用户必须重新轮换一次
      // 会话绑定 Token，否则后续新建会话、发送、停止和退出都会被 BFF 拦截。
      await api.bootstrapCsrf();
      return currentUser;
    })
    .catch(() => null);
  return initialAuthCheck;
}

export function App() {
  const client = useQueryClient();
  const [user, setUser] = useState<User | null>(null);
  const [authReady, setAuthReady] = useState(false);
  const [selected, setSelected] = useState<string | null>(null);
  const [stream, dispatch] = useReducer(reduceRun, initialStream);
  const [error, setError] = useState("");
  const abort = useRef<AbortController | null>(null);
  const followingRun = useRef<string | null>(null);
  const selectedRef = useRef<string | null>(null);
  const streamRef = useRef(initialStream);
  useEffect(() => {
    selectedRef.current = selected;
  }, [selected]);
  useEffect(() => {
    streamRef.current = stream;
  }, [stream]);
  useEffect(() => () => abort.current?.abort(), []);
  useEffect(() => {
    void bootstrapAuth()
      .then((currentUser) => {
        if (currentUser) setUser(currentUser);
      })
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
    if (!user || !threads.data) return;
    if (threads.data.length === 0) {
      if (selected !== null) setSelected(null);
      return;
    }
    if (selected && threads.data.some((thread) => thread.id === selected))
      return;
    const preferredThread =
      threads.data.find((thread) => thread.active_run_id)?.id ??
      threads.data[0].id;
    setSelected(preferredThread);
  }, [threads.data, selected, user]);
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
    const currentStream = streamRef.current;
    try {
      await consumeRunEvents(
        runId,
        dispatch,
        controller.signal,
        currentStream.runId === runId ? currentStream.lastSeq : 0,
      );
    } catch (e) {
      if ((e as Error).message === "AUTH_EXPIRED") {
        clearSessionState();
      } else setError("实时连接失败，请稍后重试");
    } finally {
      if (followingRun.current === runId) followingRun.current = null;
      const currentSelected = selectedRef.current;
      await Promise.all([
        currentSelected
          ? client.invalidateQueries({
              queryKey: ["messages", currentSelected],
            })
          : Promise.resolve(),
        client.invalidateQueries({ queryKey: ["threads"] }),
      ]);
    }
  }
  function clearSessionState() {
    api.clearAuthState();
    resetBootstrapAuthState();
    client.clear();
    dispatch({ type: "reset" });
    setError("");
    setSelected(null);
    setUser(null);
  }
  if (!authReady) return <main className="center">正在加载…</main>;
  if (!user) return <Login onSuccess={setUser} />;
  async function signOut() {
    abort.current?.abort();
    try {
      await api.logout();
    } finally {
      clearSessionState();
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
      await api.createRun(selected, content);
      await Promise.all([messages.refetch(), threads.refetch()]);
      // 新 run 的 SSE 由线程列表里的 active_run_id 驱动 follow，
      // 避免这里再发起一次重复订阅把正在建立的连接主动 abort。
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
        {stream.toolEvents.length > 0 && (
          <ToolTimeline events={stream.toolEvents} />
        )}
        {stream.skillEvents.length > 0 && (
          <SkillTimeline events={stream.skillEvents} />
        )}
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

function ToolTimeline({ events }: { events: ToolEventState[] }) {
  const label = (status: ToolEventState["status"]) => {
    switch (status) {
      case "requested":
        return "已请求";
      case "started":
        return "执行中";
      case "completed":
        return "已完成";
      case "approval.required":
        return "等待审批";
      case "failed":
        return "执行失败";
      default:
        return status;
    }
  };
  return (
    <section className="tool-timeline" aria-label="工具状态">
      {events.map((item) => (
        <div
          className={`tool-event ${item.status.replace(".", "-")}`}
          key={item.toolCallId}
        >
          <span>
            工具 {item.name}：{label(item.status)}
          </span>
          {item.argumentsPreview && (
            <small>参数预览：{item.argumentsPreview}</small>
          )}
          {item.resultPreview && <small>结果：{item.resultPreview}</small>}
          {item.message && <small>{item.message}</small>}
        </div>
      ))}
    </section>
  );
}

function SkillTimeline({ events }: { events: SkillEventState[] }) {
  return (
    <section className="skill-timeline" aria-label="Skill 状态">
      {events.map((item) => (
        <div
          className={`skill-event ${item.status}`}
          key={`${item.scope}:${item.skillKey}`}
        >
          <span>
            Skill {item.name}：{item.status === "matched" ? "已匹配" : "加载失败"}
          </span>
          <small>
            范围：{item.scope}
            {item.version ? `，版本：${item.version}` : ""}
            {item.reason ? `，原因：${item.reason}` : ""}
          </small>
          {item.message && <small>{item.message}</small>}
        </div>
      ))}
    </section>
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
