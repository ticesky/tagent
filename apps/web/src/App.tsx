import { FormEvent, useEffect, useReducer, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import * as api from "./api";
import { reduceRun, initialStream } from "./runReducer";
import type { HistoryEventState, SkillEventState, ToolEventState } from "./runReducer";
import { consumeRunEvents } from "./sse";
import type { McpServer, MemoryItem, SkillPackage, User } from "./types";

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
  const [activeView, setActiveView] = useState<"chat" | "memories" | "skills" | "mcp">(
    "chat",
  );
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
        <div className="side-tabs">
          <button className={activeView === "chat" ? "active" : ""} onClick={() => setActiveView("chat")}>
            聊天
          </button>
          <button
            className={activeView === "memories" ? "active" : ""}
            onClick={() => setActiveView("memories")}
          >
            我的记忆
          </button>
          <button className={activeView === "skills" ? "active" : ""} onClick={() => setActiveView("skills")}>
            Skill
          </button>
          {user.role === "admin" && (
            <button className={activeView === "mcp" ? "active" : ""} onClick={() => setActiveView("mcp")}>
              MCP
            </button>
          )}
        </div>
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
      {activeView === "chat" && (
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
          {stream.historyEvents.length > 0 && (
            <HistoryTimeline events={stream.historyEvents} />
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
      )}
      {activeView === "memories" && <MemoryPanel />}
      {activeView === "skills" && <SkillPanel user={user} />}
      {activeView === "mcp" && user.role === "admin" && <McpPanel />}
    </div>
  );
}

function MemoryPanel() {
  const client = useQueryClient();
  const [content, setContent] = useState("");
  const memories = useQuery({ queryKey: ["memories"], queryFn: api.listMemories });
  async function add() {
    const value = content.trim();
    if (!value) return;
    await api.createMemory(value);
    setContent("");
    await client.invalidateQueries({ queryKey: ["memories"] });
  }
  async function update(item: MemoryItem, next: string) {
    await api.updateMemory(item.id, { content: next });
    await client.invalidateQueries({ queryKey: ["memories"] });
  }
  async function remove(item: MemoryItem) {
    await api.deleteMemory(item.id);
    await client.invalidateQueries({ queryKey: ["memories"] });
  }
  return (
    <main className="admin-page">
      <h2>我的记忆</h2>
      <p>这些长期记忆会参与后续上下文。你可以随时修改或删除。</p>
      <div className="inline-form">
        <input value={content} onChange={(e) => setContent(e.target.value)} placeholder="新增一条记忆…" />
        <button onClick={() => void add()}>新增</button>
      </div>
      {memories.data?.map((item) => (
        <MemoryEditor key={item.id} item={item} onSave={update} onDelete={remove} />
      ))}
    </main>
  );
}

function MemoryEditor({
  item,
  onSave,
  onDelete,
}: {
  item: MemoryItem;
  onSave: (item: MemoryItem, value: string) => Promise<void>;
  onDelete: (item: MemoryItem) => Promise<void>;
}) {
  const [value, setValue] = useState(item.content);
  return (
    <section className="admin-card">
      <textarea value={value} onChange={(e) => setValue(e.target.value)} />
      <small>
        类型：{item.memory_type}，置信度：{item.confidence}，状态：{item.status}
      </small>
      <div className="row-actions">
        <button onClick={() => void onSave(item, value)}>保存</button>
        <button onClick={() => void onDelete(item)}>删除</button>
      </div>
    </section>
  );
}

function SkillPanel({ user }: { user: User }) {
  const client = useQueryClient();
  const [draft, setDraft] = useState({
    scope: user.role === "admin" ? "org" : "user",
    skill_key: "",
    name: "",
    triggers: "",
    content: "",
  });
  const [message, setMessage] = useState("");
  const skills = useQuery({ queryKey: ["skills"], queryFn: api.listSkills });
  async function create() {
    await api.createSkill({
      scope: draft.scope as "system" | "org" | "user",
      skill_key: draft.skill_key,
      name: draft.name || draft.skill_key,
      content: draft.content,
      trigger_keywords: draft.triggers.split(",").map((item) => item.trim()).filter(Boolean),
    });
    setDraft({ ...draft, skill_key: "", name: "", triggers: "", content: "" });
    await client.invalidateQueries({ queryKey: ["skills"] });
  }
  async function toggle(item: SkillPackage) {
    if (item.status === "active") await api.disableSkill(item.id);
    else await api.enableSkill(item.id);
    await client.invalidateQueries({ queryKey: ["skills"] });
  }
  async function validate(item: SkillPackage) {
    const result = await api.validateSkill(item.id);
    setMessage(result.ok ? "Skill 校验通过" : `Skill 校验失败：${result.errors.join("；")}`);
  }
  return (
    <main className="admin-page">
      <h2>Skill 管理</h2>
      {message && <div className="notice">{message}</div>}
      <section className="admin-card">
        <div className="grid-form">
          <select value={draft.scope} onChange={(e) => setDraft({ ...draft, scope: e.target.value })}>
            {user.role === "admin" && <option value="system">system</option>}
            {user.role === "admin" && <option value="org">org</option>}
            <option value="user">user</option>
          </select>
          <input placeholder="skill_key" value={draft.skill_key} onChange={(e) => setDraft({ ...draft, skill_key: e.target.value })} />
          <input placeholder="名称" value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} />
          <input placeholder="触发词，逗号分隔" value={draft.triggers} onChange={(e) => setDraft({ ...draft, triggers: e.target.value })} />
        </div>
        <textarea placeholder="SKILL.md 内容" value={draft.content} onChange={(e) => setDraft({ ...draft, content: e.target.value })} />
        <button onClick={() => void create()}>创建 Skill</button>
      </section>
      {skills.data?.map((item) => (
        <section className="admin-card" key={item.id}>
          <strong>{item.scope}/{item.skill_key}</strong>
          <small>{item.name} · {item.status} · {item.trigger_keywords.join(",")}</small>
          <pre>{item.content.slice(0, 300)}</pre>
          <div className="row-actions">
            <button onClick={() => void toggle(item)}>{item.status === "active" ? "停用" : "启用"}</button>
            <button onClick={() => void validate(item)}>校验</button>
          </div>
        </section>
      ))}
    </main>
  );
}

function McpPanel() {
  const client = useQueryClient();
  const [draft, setDraft] = useState({
    name: "",
    transport: "streamable_http",
    url: "",
    command: "",
    args: "",
    credential: "",
    risk: "medium",
    allowHttp: false,
  });
  const [message, setMessage] = useState("");
  const servers = useQuery({ queryKey: ["mcp-servers"], queryFn: api.listMcpServers });
  async function create() {
    const transport = draft.transport as "stdio" | "streamable_http";
    await api.createMcpServer({
      name: draft.name,
      transport,
      url: transport === "streamable_http" ? draft.url : undefined,
      command: transport === "stdio" ? draft.command : undefined,
      args: transport === "stdio" ? draft.args.split(" ").filter(Boolean) : [],
      credential_headers: draft.credential ? { Authorization: draft.credential } : {},
      risk_level: draft.risk as "low" | "medium" | "high",
      status: "active",
      allow_http: draft.allowHttp,
    });
    setDraft({ ...draft, name: "", url: "", command: "", args: "", credential: "" });
    await client.invalidateQueries({ queryKey: ["mcp-servers"] });
  }
  async function test(item: McpServer) {
    const result = await api.testMcpServer(item.id);
    setMessage(result.ok ? `MCP 校验通过，缓存工具 ${result.tools.length} 个` : `MCP 校验失败：${result.message ?? result.error_code}`);
  }
  async function toggle(item: McpServer) {
    await api.updateMcpServer(item.id, { status: item.status === "active" ? "disabled" : "active" });
    await client.invalidateQueries({ queryKey: ["mcp-servers"] });
  }
  return (
    <main className="admin-page">
      <h2>MCP 管理</h2>
      {message && <div className="notice">{message}</div>}
      <section className="admin-card">
        <div className="grid-form">
          <input placeholder="名称" value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} />
          <select value={draft.transport} onChange={(e) => setDraft({ ...draft, transport: e.target.value })}>
            <option value="streamable_http">streamable_http</option>
            <option value="stdio">stdio</option>
          </select>
          <select value={draft.risk} onChange={(e) => setDraft({ ...draft, risk: e.target.value })}>
            <option value="low">low</option>
            <option value="medium">medium</option>
            <option value="high">high</option>
          </select>
          <label>
            <input type="checkbox" checked={draft.allowHttp} onChange={(e) => setDraft({ ...draft, allowHttp: e.target.checked })} />
            允许 HTTP
          </label>
        </div>
        <input placeholder="streamable_http URL" value={draft.url} onChange={(e) => setDraft({ ...draft, url: e.target.value })} />
        <input placeholder="stdio command" value={draft.command} onChange={(e) => setDraft({ ...draft, command: e.target.value })} />
        <input placeholder="stdio args，用空格分隔" value={draft.args} onChange={(e) => setDraft({ ...draft, args: e.target.value })} />
        <input placeholder="Authorization 凭据，保存后不回显" value={draft.credential} onChange={(e) => setDraft({ ...draft, credential: e.target.value })} />
        <button onClick={() => void create()}>创建 MCP Server</button>
      </section>
      {servers.data?.map((item) => (
        <section className="admin-card" key={item.id}>
          <strong>{item.name}</strong>
          <small>{item.transport} · {item.risk_level} · {item.status}</small>
          <small>{item.url ?? item.command}</small>
          <small>凭据字段：{[...item.credential_header_names, ...item.credential_env_names].join(",") || "无"}</small>
          <div className="row-actions">
            <button onClick={() => void test(item)}>测试</button>
            <button onClick={() => void toggle(item)}>{item.status === "active" ? "停用" : "启用"}</button>
          </div>
        </section>
      ))}
    </main>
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

function HistoryTimeline({ events }: { events: HistoryEventState[] }) {
  return (
    <section className="history-timeline" aria-label="历史原文命中">
      {events.map((item, index) => (
        <div className="history-event" key={`${index}-${item.injectedCount}`}>
          <span>历史原文命中：{item.injectedCount} 条</span>
          {item.hits.map((hit) => (
            <small key={`${hit.threadId}:${hit.messageId}:${hit.sequence}`}>
              {hit.selected ? "已注入" : "未注入"} · {hit.sourceType} · seq {hit.sequence} · score {hit.score}
              {hit.snippet ? ` · ${hit.snippet}` : ""}
              {hit.filterReasons.length > 0
                ? ` · ${hit.filterReasons.join("，")}`
                : ""}
            </small>
          ))}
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
