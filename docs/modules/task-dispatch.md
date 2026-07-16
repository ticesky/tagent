# 任务投递模块

## 1. 模块目标与不负责的范围

本模块可靠地把已提交的 MySQL Outbox 转为 Celery 任务。它负责发布重试、竞争消费、投递标记和重复投递安全；Worker/Celery 重试负责租约过期后的恢复。本模块不负责执行模型、修改用户消息、浏览器事件流或通用消息总线。

## 2. 主要组件及依赖关系

- Agent API 事务：创建 Run 时写 `outbox_events`。
- Dispatcher 进程：轮询、锁定和发布 Outbox。
- MySQL：Outbox 事实来源及 Run 租约。
- Redis/Celery：至少一次任务传输。
- Agent Worker：以状态、租约和 Run 行锁吸收重复投递。

Dispatcher 与 Worker 使用同一 Python 代码镜像，以不同启动命令运行，减少镜像体积和版本漂移。

## 3. API 或内部接口

Outbox payload 只包含：

```json
{
  "schema_version": "1.0",
  "type": "run.execute",
  "run_id": "uuidv7"
}
```

内部操作：

```text
claim_batch(limit) -> list[OutboxEvent]
publish(event) -> broker_task_id
mark_published(event_id, broker_task_id)
record_failure(event_id, error_code, next_attempt_at)
recover_stale_dispatches() -> count
recover_expired_runs() -> count
```

## 4. 数据模型和状态机

`outbox_events` 保存 `id`、`aggregate_id`、`event_type`、安全 payload、`status`、`attempts`、`next_attempt_at`、`locked_at`、`dispatched_at` 和时间戳。

```text
[pending] --Dispatcher 领取--> [dispatching]
    ^                              |
    |                              +--发布成功--> [dispatched]
    |                              |
    +--失败/30秒租约超时/退避到期--+

[dispatched] --Broker 重复投递--> [允许，Worker 租约保证幂等]
```

Outbox 不是精确一次投递。系统用“数据库原子写入 + Broker 至少一次 + Worker 幂等领取”实现业务上的单次有效执行。

## 5. 正常流程字符图

```text
[MySQL Outbox]
       |
       | SELECT ... FOR UPDATE SKIP LOCKED
       v
[Dispatcher A/B]
       |
       +--提交短事务，记录临时锁
       |
       +--发布 run_id----------> [Redis/Celery]
       |                              |
       +--标记 published              v
                                [Agent Worker]
                                      |
                                      +--竞争 Run 租约
```

数据库锁事务不跨越网络发布，以免 Broker 延迟长期占用 MySQL 行锁。

## 6. 失败、取消和恢复流程字符图

```text
[发布失败]
    |
    +--清除临时锁
    +--attempts + 1
    +--指数退避（最大60秒）
    +--到 next_attempt_at 后重试

[发布成功但标记前崩溃]
    |
    +--锁超时后再次发布------> [可能重复 Celery 任务]
                                   |
                                   +--只有一个 Worker 获得租约

[Worker 崩溃] --> [Celery 未确认任务重投]
                       |
                       +--租约过期扫描补写 Outbox
                                      |
                                      +--Worker 覆盖恢复

[Run 已 cancelling/终态] --> [Worker 领取时跳过或完成取消]
```

## 7. 权限、安全、并发和幂等规则

- 多个 Dispatcher 使用 `FOR UPDATE SKIP LOCKED` 分片，不重复持有同一事件；领取事务保持短小。
- payload 不含用户正文、内部 JWT、Cookie、Provider Key 或数据库凭据，只传不可猜但仍需校验的 Run ID。
- `dispatched_at` 只在 Broker 发布调用成功后写入；发布状态未知时选择允许重复，不能丢任务。
- `task_id` 使用 Outbox ID；即使发布结果未知而重复投递，Worker 也重新检查 Run 状态与租约。
- Worker 必须重新从数据库校验 Run 状态，不信任任务 payload。
- 错误日志记录 Outbox ID、Run ID、尝试次数和规范化错误码，不记录连接串。

## 8. 配置项

| 配置 | 默认值 | 说明 |
| --- | --- | --- |
| `OUTBOX_POLL_MS` | `500`（有工作时 `200ms`） | 空闲/活跃轮询间隔 |
| `OUTBOX_BATCH_SIZE` | `20` | 单批领取数量 |
| 发布临时锁 | `30秒` | `dispatching` 超时回收 |
| `OUTBOX_MAX_BACKOFF_SECONDS` | `60` | 退避上限 |
| `CELERY_BROKER_URL` | `redis://redis:6379/0` | Broker 地址 |

## 9. 测试场景

- Run 事务提交后生成 Outbox，事务回滚时不可见。
- 两个 Dispatcher 并发领取不同记录，跳过已锁记录。
- 发布失败退避、Redis 恢复后成功、标记前崩溃导致重复。
- 重复任务只有一个 Worker 获得租约。
- 租约过期生成唯一恢复投递，旧 Worker 不能继续写。
- cancelled、failed、succeeded Run 的迟到任务安全跳过。
- 集成测试使用真实 MySQL 和 Redis，不能用 SQLite 模拟 `SKIP LOCKED`。

## 10. 当前限制和后续扩展点

本轮只有 `run.execute` 一类任务，未提供死信管理 UI、跨区域 Broker 或优先队列。Outbox 类型、版本与安全 payload 可扩展工具结果回调等任务；在引入结果未知的外部工具前需增加专门的幂等和人工恢复语义。
