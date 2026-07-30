# 会话、消息与 Run 模块

## 1. 模块目标与不负责的范围

本模块负责用户会话、消息、Run 的领域数据、所有权、幂等创建、单会话并发约束和状态转换。它不负责模型选择、Token 生成、浏览器认证或 Celery 投递实现，也不提供 Agent 管理、长期记忆、RAG 和分支会话。

## 2. 主要组件及依赖关系

- FastAPI 路由：校验内部 JWT 并映射领域错误。
- 会话服务：查询并校验 `threads.user_id` 与 `org_id`。
- Run 服务：在一个 MySQL 事务内保存用户消息、Run、生命周期事件与 Outbox。
- MySQL：事实来源；Redis 不是 Run 最终状态的事实来源。
- Dispatcher：只消费提交后的 `outbox_events`。

固定 `agent_key=general` 与 `runtime_version=0.1.0` 随 Run 保存，后续增加 Agent 版本时不破坏历史记录。

## 3. API 或内部接口

| 接口 | 说明 |
| --- | --- |
| `POST /api/v1/threads` | 新建当前用户会话 |
| `GET /api/v1/threads` | 按更新时间倒序列出当前用户会话 |
| `GET /api/v1/threads/{thread_id}/messages` | 返回已持久化历史消息 |
| `POST /api/v1/threads/{thread_id}/runs` | 创建用户消息和 Run |
| `GET /api/v1/runs/{run_id}` | 查询 Run 状态 |
| `GET /api/v1/runs/{run_id}/events` | SSE 事件流，支持 `Last-Event-ID` |
| `POST /api/v1/runs/{run_id}/cancel` | 请求取消活动 Run |

创建 Run 必须携带非空 `Idempotency-Key` 请求头以及 `client_message_id`、`content`。活动 Run 冲突返回 `RUN_ACTIVE`；重复约束或幂等键用于其他会话时返回中文 `409`。为避免泄露资源存在性，跨用户访问与不存在均返回 `404`。

## 4. 数据模型和状态机

- `threads`：所有者、标题、`active_run_id`、时间戳。
- `messages`：会话、关联 Run、客户端消息 ID、角色、正文、状态。
- `runs`：会话、用户级幂等键、状态、租约、序号、错误信息、固定运行时标识。
- `run_events`：生命周期事件及 Snapshot，按 `(run_id, seq)` 唯一。
- `outbox_events`：待投递任务、尝试次数、下次尝试和投递时间。
- `runtime_checkpoints`：模型调用边界和尝试编号，不保存密钥。

全部主键使用 UUIDv7，以兼顾全局唯一性和索引局部性。

```text
[queued] --Worker 领取--> [running] --成功--> [succeeded]
    |                         |  |
    | 取消                    |  +--错误----> [failed]
    v                         |
[cancelling] <---------------+ 取消
    |
    +--Worker 确认----------> [cancelled]

终态：succeeded / failed / cancelled
```

## 5. 正常流程字符图

```text
[BFF] --POST runs + Idempotency-Key--> [FastAPI]
                                           |
                                      BEGIN TRANSACTION
                                           |
                                  锁定 Thread 并验 owner
                                           |
                                  检查 active_run_id
                                           |
                                  检查用户级幂等键
                                           |
                                  保存 user Message
                                           |
                                  创建 queued Run
                                           |
                                  写 run.queued + Outbox
                                           |
                                  更新 active_run_id
                                           |
                                         COMMIT
```

相同用户、相同会话和幂等键返回原 Run，不再创建消息或 Outbox；同一键用于其他会话返回冲突。

## 6. 失败、取消和恢复流程字符图

```text
[创建 Run]
    +--已有活动 Run----------> [409 RUN_ACTIVE]
    +--同键用于其他会话------> [409 幂等冲突]
    +--事务失败--------------> [整体回滚，无孤立消息]

[取消请求] --行锁--> [queued/running]
    |                    |
    |                    +--改为 cancelling
    |                    +--写 run.cancelling
    |                    +--发布 Redis 取消信号
    v
[Worker 检查信号] --保留草稿--> [message=cancelled, run=cancelled]

[Worker 中断] --租约过期--> [重新投递]
    |                         |
    |                         +--覆盖旧草稿后重新生成
    v
[客户端] --重连/刷新--> [事件重放或 Snapshot]
```

终态取消重复请求返回当前 Run；成功 Run 不会被改写成 cancelled。

## 7. 权限、安全、并发和幂等规则

- 每次读取或写入都同时限定资源 ID 和 JWT `sub`，不能只依赖 BFF。
- 创建 Run 先对 Thread 执行 `SELECT ... FOR UPDATE`；`active_run_id` 是数据库级串行化锚点。
- `(user_id, idempotency_key)` 唯一约束保证重试不重复；同键仅允许返回同一会话的原 Run。
- `(thread_id, client_message_id)` 唯一，防止浏览器重试生成重复用户消息。
- 只有数据库事务提交后 Dispatcher 才可见任务。终态事务必须清除匹配的 `thread.active_run_id`。
- 内容长度在 API 边界限制；日志只记录长度与哈希，不记录完整消息。
- 状态转换使用条件更新或行锁，重复 Worker 投递不能让状态倒退。

## 8. 配置项

| 配置 | 默认值 | 说明 |
| --- | --- | --- |
| `DATABASE_URL` | 无 | MySQL 异步连接串 |
| 请求字段约束 | `100000` 字符 | 单条用户消息字符上限 |
| `INTERNAL_JWT_SECRET` | 无 | 校验 BFF 内部 JWT |
| `RUN_LEASE_SECONDS` | `30` | Worker 租约时长 |

## 9. 测试场景

- 新建、列表、历史消息顺序和跨用户 `404`。
- 相同用户、同会话和幂等键返回同一 Run；同键用于其他会话冲突。
- 并发创建两次 Run 时只成功一次，且不存在孤立消息和重复 Outbox。
- queued/running 取消、重复取消、终态取消和清理 `active_run_id`。
- Worker 重复投递、租约竞争、非法状态转换和终态不可逆。
- MySQL 在事务任一步骤失败时全部回滚。

## 10. 当前限制和后续扩展点

本模块仍没有会话改名、删除、分页游标公开协议、消息编辑、分支或 Agent 选择。长期记忆和上下文压缩由独立模块处理，不改变 Run 主状态模型；数据结构继续预留 `agent_key`、`runtime_version` 和事件扩展。
