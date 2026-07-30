# Agent 运行时模块

## 1. 模块目标与不负责的范围

本模块在 Worker 中执行唯一通用 Agent，把 Run 上下文转换为记忆上下文、历史原文召回、Skill 上下文、工具状态、模型流和可靠回复。它负责 LangGraph 节点、租约、Checkpoint、草稿覆盖、取消检查、长期记忆、上下文压缩、历史精确检索、Skill 匹配、工具/MCP 循环和终态提交；不负责任务首次投递、HTTP 鉴权、Provider 凭据管理或 RAG。

## 2. 主要组件及依赖关系

- Celery Worker：并发数默认 2，接收 `execute_run(run_id)`。
- `RunLease`：竞争领取并在 Delta 写入时续租，隔离重复任务。
- LangGraph：`load_context -> egress_guard -> memory_context -> history_retrieval -> skill_context -> tool_loop -> call_model -> persist_answer`。
- Memory Context：注入长期记忆、短期摘要和最近消息，成功 Run 后刷新摘要和长期记忆。
- History Retrieval：按需从 `history_search_index` 召回少量历史原文片段，成功 Run 后派生索引。
- Skill Context：加载 `system/org/user` 三类 Skill，发出 `skill.*` 事件。
- Tool Loop：在模型调用前执行内置 `calculator` 或 MCP 工具，发出 `tool.*` 和 `approval.required` 事件。
- Provider Registry：提供 `mock` 或 `anthropic` 流；其中 Anthropic 由 LangChain 适配器承接兼容网关差异。
- MySQL：Run、消息草稿、生命周期事件、工具状态事件和 Checkpoint 的事实来源。
- Redis：Celery broker、取消信号和实时 Delta Stream。

## 3. API 或内部接口

任务接口只接受 `run_id`，用户身份、消息内容、Provider 配置均从可信数据库和进程环境读取，禁止进入 Celery 消息。关键内部接口：

```text
claim_run(run_id, worker_id, lease_seconds) -> ClaimResult
renew_lease(run_id, worker_id) -> bool
load_context(run_id) -> RuntimeState
check_egress(messages) -> GuardDecision
stream_model(state, cancel_token) -> AsyncIterator[str]
maybe_run_tool_loop(run_id, messages, cancel_token) -> messages | cancelled
maybe_apply_skill_context(run_id, messages, org_id, user_id) -> messages
build_memory_context_messages(thread_id, org_id, user_id) -> messages
build_history_retrieval_context(thread_id, org_id, user_id, messages) -> messages
flush_draft(run_id, content, delta) -> seq
finish_run(run_id, outcome) -> None
```

## 4. 数据模型和状态机

运行图：

```text
[load_context]
       |
       v
[egress_guard] --阻断--> [persist_answer: failed]
       | 允许
       v
[memory_context] --记忆DLP阻断--> [persist_answer: failed]
       | 允许
       v
[history_retrieval] --召回失败降级--> [skill_context]
       | 可注入
       v
[skill_context] --Skill失败/DLP阻断--> [persist_answer: failed]
       | 无Skill或Skill完成
       v
[tool_loop] --工具失败/审批阻断--> [persist_answer: failed]
       | 无工具或工具完成
       v
[call_model] --流式 Delta--> [草稿 + Redis Stream]
       |
       v
[persist_answer] --> [message.completed + run.completed]
```

`runtime_checkpoints` 记录 `run_id`、`stage`、版本、状态摘要、校验和与时间。边界为 `before_model`、`before_tool`、`tool_started`、`tool_failed`、`tool_dlp_blocked`、`tool_blocked` 与 `after_model`；DLP 阻断另记 `egress_blocked`（仅规则与哈希）。首轮不保存模型内部 Token 游标，也不承诺 Token 级续写。

## 5. 正常流程字符图

```text
[Celery task]
    |
    +--条件更新领取租约------> [Run running]
    |                              |
    |                              +--run.started
    |                              +--before_model Checkpoint
    v
[LangGraph] --通过 Egress Guard--> [Memory Context]
    |                                  |
    |                                  +--长期记忆/摘要/最近消息
    v                                  v
[History Retrieval] <------------ [压缩后上下文]
    |                                  |
    |                                  +--history.retrieved
    v                                  v
[Skill Context] <---------------- [历史原文system context]
    |
    |                                  +--skill.matched/failed
    v                                  v
[Tool Loop] <-------------------- [Skill system context]
    |                                  |
    |                                  +--tool.requested/started/completed
    |                                  |
    v                                  v
 [Provider] <-------------------- [工具结果上下文]
    |
    |<---------文本块------------------+
    |
    +--100ms/256字符合并 Delta--> [Redis Stream]
    +--1秒/2KB 保存草稿---------> [MySQL message]
    +--写入 Delta 时续租----------> [MySQL run]
    |
    +--流结束--> [after_model Checkpoint]
                     |
                     +--事务保存完整消息
                     +--message.completed
                     +--run.completed
                     +--清除 active_run_id
```

## 6. 失败、取消和恢复流程字符图

```text
[生成中]
    +--收到取消信号/发现 cancelling--> [停止读取 Provider]
    |                                     |
    |                                     +--最后一次保存草稿
    |                                     +--消息标记 cancelled
    |                                     +--Run 标记 cancelled
    |
    +--Provider 超时/错误-------------> [消息 failed + Run failed]
    |
    +--Skill加载/DLP阻断--------------> [skill.failed + Run failed]
    |
    +--记忆DLP阻断--------------------> [Run failed: MEMORY_DLP_BLOCKED]
    |
    +--工具参数/超时/DLP/审批阻断-----> [tool.failed + Run failed]
    |
    +--进程崩溃-----------------------> [租约停止续期]
                                           |
                                     [租约过期扫描重投]
                                           |
                                      清空旧草稿
                                           |
                                      从头重新生成
```

恢复任务仅在旧租约过期后领取，并先清空旧草稿从头生成，不能把两次模型输出拼接；SSE 发现序号缺口时以 MySQL 草稿 Snapshot 覆盖客户端。

## 7. 权限、安全、并发和幂等规则

- 领取使用状态、租约时间和所有者条件更新；重复 Celery 任务最多一个获得写权限。
- 重复任务看到未过期租约会安全确认并跳过；过期扫描补写 Outbox 后才能覆盖恢复，终态行锁防止状态倒退。
- 取消信号只是加速通知，数据库 `cancelling` 才是可靠事实；每个模型块前后均检查。
- 生命周期事件与 Run 状态在同一事务写入。终态提交使用唯一约束和条件更新保证幂等。
- 工具状态事件先落 MySQL 再发布 Redis，避免事务回滚后前端看到幽灵工具状态。
- Skill 匹配事件先落 MySQL 再发布 Redis，事件不包含 Skill 正文。
- 工具结果回灌模型前再次做 DLP；命中后只记录规则编号和哈希，不写敏感原文。
- Skill 正文注入模型前做 DLP；命中后只记录规则编号和哈希，不写敏感原文。
- 长期记忆和会话摘要注入模型前做 DLP；压缩不删除完整历史消息。
- 历史召回只读取 active 片段，DLP 命中片段不入 prompt；调试事件只含安全 snippet、哈希和元数据。
- Checkpoint 不包含 API Key、原始命中敏感文本或不必要的完整提示词。
- LangGraph 节点保持显式边界；后续 Skill、MCP 和远程工具继续沿用同一租约协议。

## 8. 配置项

| 配置 | 默认值 | 说明 |
| --- | --- | --- |
| `CELERY_BROKER_URL` | `redis://redis:6379/0` | Celery broker |
| `WORKER_CONCURRENCY` | `2` | 本地并发，控制内存压力 |
| `RUN_LEASE_SECONDS` | `30` | 租约长度 |
| `DRAFT_FLUSH_SECONDS` | `1` | 草稿最大保存间隔 |
| `DRAFT_FLUSH_BYTES` | `2048` | 草稿保存字节阈值 |
| `DELTA_FLUSH_MS` | `100` | Delta 最大合并时间 |
| `DELTA_FLUSH_CHARS` | `256` | Delta 字符阈值 |
| `TOOL_EXECUTION_ENABLED` | `true` | 是否启用内置工具循环 |
| `TOOL_TIMEOUT_SECONDS` | `10` | 单次工具执行超时 |
| `TOOL_REQUIRE_APPROVAL` | `false` | 是否强制工具进入审批阻断 |
| `MCP_ENABLED` | `true` | 是否启用 MCP 工具 |
| `MCP_SERVERS_JSON` | `[]` | MCP Server 配置 |
| `MCP_DATABASE_ENABLED` | `true` | 是否加载数据库 MCP 配置 |
| `SKILL_ENABLED` | `true` | 是否启用 Skill 匹配 |
| `SKILL_ROOT_DIR` | `skills` | 文件 Skill 根目录 |
| `SKILL_MAX_MATCHES` | `5` | 单次 Run 最大命中 Skill 数 |
| `SKILL_MAX_CONTENT_CHARS` | `8000` | 单个 Skill 最大正文字符数 |
| `MEMORY_ENABLED` | `true` | 是否启用记忆上下文 |
| `CONTEXT_RECENT_MESSAGES` | `12` | 最近原文消息数量 |
| `HISTORY_RETRIEVAL_ENABLED` | `true` | 是否启用历史原文召回 |
| `HISTORY_RETRIEVAL_SCOPE` | `thread` | 默认只检索当前会话 |
| `HISTORY_RETRIEVAL_MAX_RESULTS` | `5` | 单次最多注入历史片段 |
| `HISTORY_RETRIEVAL_MAX_SNIPPET_CHARS` | `800` | 单条历史片段最大字符数 |
| `HISTORY_RETRIEVAL_MIN_SCORE` | `20` | 历史召回最低分 |

## 9. 测试场景

- 正常图节点顺序、Checkpoint 边界、草稿刷新阈值和终态事件顺序。
- 两个 Worker 同时领取、重复投递、有效租约拒绝和租约过期恢复。
- queued 与 running 取消，取消后无 `run.completed`。
- 模型超时、中途失败、空响应和 DLP 阻断。
- 工具正常完成、审批阻断、参数非法、超时、DLP 阻断和取消竞态。
- MCP stdio、streamable HTTP、协议错误和远端失败。
- 三类 Skill 匹配、覆盖、DLP 阻断和上下文注入。
- 长期记忆注入、自动抽取、摘要覆盖和上下文压缩。
- 历史原文索引、触发召回、最近消息去重、状态过滤和 `history.retrieved` 事件。
- Worker 在不同边界崩溃，租约过期后重投并覆盖旧草稿。
- Redis 不可用时仍保存 MySQL 草稿，客户端通过 Snapshot 恢复。

## 10. 当前限制和后续扩展点

当前图仍是单工具、单模型调用，不从具体 Token 继续，也不执行并行步骤。RAG、复杂审批和多 Agent 尚未实现。Checkpoint 和通用事件信封为后续稳定 attempt、`plan.*`、`step.*`、更多 `tool.*` / `skill.*` 事件及工具循环预留边界。
