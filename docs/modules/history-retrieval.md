# 历史原文精确检索模块

## 1. 模块目标与不负责的范围

本模块负责在长期记忆和会话摘要之外，按需找回少量高价值历史原文片段，用来补回摘要压缩后容易丢失的数字、代码、配置、报错、决策和工具结果。它只影响发给模型的上下文，不删除、不重写 `messages` 完整历史。

本模块不负责知识库 RAG、向量数据库、用户主动搜索页面、多 Agent 共享历史、外部文档检索，也不重复保存长期记忆和会话摘要。

## 2. 主要组件及依赖关系

- `messages`：完整历史原文事实源。
- `history_search_index`：从消息和工具完成事件派生的可检索片段索引。
- `history_retrieval_events`：记录每次 Run 的召回 query 哈希、安全预览、候选、分数、过滤原因和注入数量。
- Worker `history_retrieval`：在 `memory_context` 后、`skill_context` 前执行召回和 prompt 注入。
- SSE `history.retrieved`：向前端推送安全调试元数据。
- Web `HistoryTimeline`：只读展示本轮历史命中，不参与消息正文持久化。

## 3. API 或内部接口

```text
GET /api/v1/runs/{run_id}/history-retrievals

refresh_history_search_index(...)
build_history_retrieval_context(...)
record_history_retrieval(...)
```

只读调试接口必须先校验 Run 所有权；返回命中元数据和安全 snippet，不返回隐藏、删除、拒绝或 DLP 命中原文。

SSE 事件：

```text
history.retrieved
payload:
  injected_count
  hits[]
    message_id
    thread_id
    run_id
    sequence
    role
    source_type
    score
    snippet
    content_hash
    filter_reasons
    selected
```

## 4. 数据模型和状态机

`history_search_index.status`：

```text
[active] --源消息更新覆盖--> [hidden]
   |
   +--后续人工治理-------> [deleted]
   |
   +--DLP/策略拒绝------> [rejected]

检索阶段只读取 active。
```

`history_retrieval_events` 每次触发召回写入一条记录：

```text
[触发召回]
     |
     +--无候选--------> injected_count=0
     |
     +--有候选--------> 记录候选分数/原因
                              |
                              +--Top N 注入 prompt
```

## 5. 正常流程字符图

```text
[Run succeeded]
      |
      +--读取本轮 user/assistant 消息
      +--读取 tool.completed result_preview
      v
[片段抽取]
      |
      +--代码块 / 配置 / 报错 / 决策 / 工具结果
      +--DLP 安全检查
      v
[history_search_index active/rejected]


[下一轮 Run running]
      |
      v
[memory_context]
      |
      v
[history_retrieval]
      |
      +--历史指代触发：之前/上次/刚才/你说过/找回/原文
      +--按 org_id/user_id/thread_id/status 过滤
      +--最近消息去重、摘要覆盖范围降权、DLP 检查
      +--关键词/来源/时间 rerank
      v
[历史原文 system block]
      |
      v
[skill_context -> tool_loop -> provider]
```

## 6. 失败、取消和恢复流程字符图

```text
[索引构建]
      +--片段命中DLP----> [status=rejected，snippet为空，只存规则和hash]
      +--Worker重试-----> [按 message_id + content_hash 幂等更新]

[召回阶段]
      +--未触发---------> [不写事件，不注入]
      +--无命中---------> [写 history_retrieval_events，injected_count=0]
      +--审计写失败-----> [静默降级，继续模型调用]
      +--命中DLP--------> [过滤，不进 prompt]

[SSE断线]
      |
      +--history.retrieved 已持久化到 run_events，可按 seq 重放
      +--游标过期时由 run.snapshot / message.snapshot 恢复正文
```

历史检索失败不能把已成功生成的 Run 改成失败态；它只是上下文增强，不是业务终态。

## 7. 权限、安全、并发和幂等规则

- 检索必须先按 `org_id/user_id/thread_id/status` 过滤，默认只查当前 Thread。
- `HISTORY_RETRIEVAL_CROSS_THREAD_ENABLED=false` 时，即使索引里有同用户其他 Thread，也不能召回。
- `rejected/deleted/hidden` 片段不进入模型上下文。
- 当前用户输入和最近原文消息优先级最高；历史召回不会覆盖当前输入。
- 命中 DLP 的片段不保存原文，不注入 prompt，只保存规则编号、内容哈希和拒绝状态。
- `history_retrieval_events.query_preview` 先脱敏再截断；完整 query 不落审计 payload。
- Worker 重试通过内容哈希和唯一约束避免重复索引；旧 active 片段被新抽取结果覆盖时转为 `hidden`。
- SSE payload 只包含安全 snippet 和元数据，前端不写入 LocalStorage。

## 8. 配置项

| 配置 | 默认值 | 说明 |
| --- | --- | --- |
| `HISTORY_RETRIEVAL_ENABLED` | `true` | 是否启用历史原文召回 |
| `HISTORY_RETRIEVAL_SCOPE` | `thread` | 默认只检索当前会话 |
| `HISTORY_RETRIEVAL_MAX_RESULTS` | `5` | 单次最多注入条数 |
| `HISTORY_RETRIEVAL_MAX_SNIPPET_CHARS` | `800` | 单条 snippet 最大长度 |
| `HISTORY_RETRIEVAL_MIN_SCORE` | `20` | 注入最低分 |
| `HISTORY_RETRIEVAL_CROSS_THREAD_ENABLED` | `false` | 是否允许跨当前用户其他会话召回 |
| `CONTEXT_RECENT_MESSAGES` | `12` | 最近原文消息去重窗口 |
| `CONTEXT_MAX_TOKENS` | `12000` | 注入后仍必须满足上下文预算 |

## 9. 测试场景

- 代码块、配置、报错、决策和工具结果能生成 active 索引。
- 普通闲聊不生成有效索引。
- DLP 命中片段只生成 rejected 记录，snippet 为空。
- 相同 message/content_hash 重试不重复建索引。
- 默认只召回当前 Thread，跨用户、跨组织、跨 Thread 被过滤。
- 最近消息不重复注入；摘要覆盖范围内的强细节可保留、普通内容降权。
- `rejected/deleted/hidden` 不召回。
- `history.retrieved` 契约可解析，旧前端未知事件仍安全忽略。
- 调试 API 只能查看自己的 Run 命中元数据。

## 10. 当前限制和后续扩展点

v1 使用 MySQL 派生索引和规则 rerank，不引入向量数据库；适合补回精确历史细节，但不适合作为知识库问答。后续可扩展：

- embedding / BM25 / hybrid search，提高长历史召回质量。
- 用户主动历史搜索页。
- 被用户否定内容的显式 `rejected` 管理入口。
- 与 RAG 区分的“聊天历史精确检索”工作台。
- 更细粒度的 `history.filtered`、`history.indexed` 和审计检索。
