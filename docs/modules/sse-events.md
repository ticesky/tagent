# SSE 事件模块

## 1. 模块目标与不负责的范围

本模块定义稳定事件信封、事件序号、实时 Delta、持久生命周期、重放、去重和 Snapshot 覆盖语义，让页面可在断线和刷新后恢复。它不负责 WebSocket、跨 Run 全局订阅、永久事件归档或浏览器后台通知。

## 2. 主要组件及依赖关系

- `event-contracts`：Zod Schema、TypeScript 类型与已知事件列表。
- Agent API：校验 Run 所有权，组合 MySQL 与 Redis 事件。
- MySQL `run_events` 与消息草稿：生命周期和恢复事实来源。
- Redis Stream：有限保留的高频 Delta。
- BFF：携带内部 JWT 代理 SSE，不缓存响应。
- Web Run Reducer：按 `run_id + seq` 去重，应用 Snapshot，并展示工具、Skill 和历史召回调试状态。

## 3. API 或内部接口

`GET /api/v1/runs/{run_id}/events` 返回 `text/event-stream`，浏览器用 `Last-Event-ID` 传最后确认的事件 ID。服务端输出：

```text
id: evt_uuid
event: message.delta
data: {完整 JSON 信封}

```

统一信封字段为 `id`、`seq`、`schema_version=1.0`、`type`、`run_id`、`thread_id`、`occurred_at`、`payload`。首轮实际发送 `run.queued`、`run.started`、`run.cancelling`、`run.cancelled`、`run.failed`、`run.completed`、`run.snapshot`、`message.delta`、`message.snapshot`、`message.completed`、`tool.requested`、`tool.started`、`tool.completed`、`tool.failed`、`approval.required`、`skill.matched`、`skill.failed`、`history.retrieved`。协议仍保留 `plan.*`、`step.*`、`skill.*`、`tool.*`、`approval.*`、`history.*` 的扩展空间，供后续更细粒度事件复用。

## 4. 数据模型和状态机

每个 Run 的 `seq` 严格单调递增，事件 ID 全局唯一。生命周期事件、工具状态事件、Skill 状态事件和历史召回调试事件持久化到 MySQL；Delta 合并后写 Redis Stream，同时完整草稿周期性覆盖到 MySQL。

```text
[disconnected] --连接--> [connecting] --收到事件--> [open]
      ^                       |                       |
      |                       +--失败----------------+
      |                                               |
      +---------------网络断开------------------------+

[open] --Run 终态事件--> [closed]
```

Snapshot 是权威覆盖，不是增量。收到 `message.snapshot` 或 `run.snapshot` 后，客户端丢弃该 `last_seq` 以前的本地草稿推导状态。

## 5. 正常流程字符图

```text
[Worker 文本块]
      |
      +--最多 100ms 或 256 字符合并
      v
[分配 run seq] ---> [Redis Stream: message.delta]
      |
      +--1秒或2KB--> [MySQL 完整草稿]

[Agent API] <---XREAD--- [Redis Stream]
      |
      v
[BFF SSE 代理] ----> [浏览器 Run Reducer]
                           |
                           +--run_id + seq 去重
                           +--未知 type 记录调试并忽略
                           +--tool.* / approval.required 进入工具状态区
                           +--skill.* 进入Skill状态区
                           +--history.retrieved 进入历史命中调试区
```

## 6. 失败、取消和恢复流程字符图

```text
[客户端断线]
      |
      v
[携带 Last-Event-ID 重连]
      |
      +--游标仍在保留窗口--> [从下一 seq 重放]
      |                           |
      |                           +--继续实时订阅
      |
      +--游标未知/已过期----> [读取 MySQL Run + 草稿]
                                  |
                                  +--生成 run.snapshot
                                  +--生成 message.snapshot
                                  |
                                  v
                              [客户端覆盖草稿]

[Redis 丢失] --> [不伪造缺失 Delta] --> [立即用 MySQL Snapshot 恢复]
```

取消后可发送最后一个 `message.snapshot` 和 `run.cancelled`，但绝不能发送 `message.completed`、`run.completed` 或伪造工具成功事件。

## 7. 权限、安全、并发和幂等规则

- 建立流前必须按 JWT `sub` 查询 Run 所有者；保持连接期间 Session 到期由 BFF 的重连鉴权处理。
- `seq` 在数据库或原子序号分配器中产生，多个写入者不能重复。`(run_id, seq)` 唯一。
- 客户端仅接受与当前 `run_id` 匹配且 `seq` 更大的增量；重复事件安全忽略。
- Snapshot 的 `last_seq` 小于客户端已确认序号时忽略，避免旧快照回滚新内容。
- SSE 响应设置禁止代理缓冲和缓存，定期发送注释心跳；心跳不是业务事件，不增加 `seq`。
- payload 不包含 Cookie、内部 JWT、模型密钥或 DLP 原文。错误事件仅返回稳定错误码和安全中文提示。
- `history.retrieved` 只包含命中数量、来源锚点、分数、哈希和安全 snippet；query 原文不进入 SSE。

## 8. 配置项

| 配置 | 默认值 | 说明 |
| --- | --- | --- |
| `REDIS_URL` | `redis://redis:6379/1` | 实时 Stream 与取消信号 |
| `RUN_EVENT_RETENTION_SECONDS` | `3600` | Delta Stream 保留目标 |
| `SSE_HEARTBEAT_SECONDS` | `15` | 注释心跳间隔 |
| `SSE_RETRY_MS` | `1000` | 建议客户端重连延迟 |
| `DELTA_FLUSH_MS` | `100` | 最大合并间隔 |
| `DELTA_FLUSH_CHARS` | `256` | 字符合并阈值 |

## 9. 测试场景

- 事件信封 Schema、已知类型与未来未知类型兼容。
- 正常实时顺序、重复事件、乱序防御和不同 Run 隔离。
- `Last-Event-ID` 精确重放，游标不存在、过期和来自其他 Run。
- Snapshot 覆盖本地草稿，旧 Snapshot 不回滚新状态。
- Redis Stream 丢失、API 重启、浏览器断线和刷新恢复。
- 取消后没有完成事件，工具和 Skill 失败事件不泄露内部异常。
- 历史召回事件可重放，未知 `history.*` 子事件仍安全忽略。
- 跨用户建立流被拒，代理不缓存且断开时释放 Redis 连接。

## 10. 当前限制和后续扩展点

事件只按单 Run 订阅，高频 Delta 仅有限期保留；生命周期审计、工具状态、Skill 状态和历史召回调试事件保存在 MySQL。本信封和未知事件策略已为计划、Step 以及未来更细的工具/审批/Skill/历史检索子事件预留，未来增加类型通常无需升级 `schema_version`，只有破坏字段语义时才升级。
