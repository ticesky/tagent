# 运维手册

> 当前迭代使用幂等的启动建表支持空环境；它不会修改已有列。进入生产升级流程前必须补齐Node与Python的版本化数据库迁移，不可用自动建表代替Schema升级。

## 启动、检查与停止

```bash
docker compose up --build -d
docker compose ps
docker compose logs --tail=200 bff agent-api agent-dispatcher agent-worker
docker compose down
```

`down` 默认保留命名数据卷。项目不会自动执行 `docker system prune`、`docker volume prune` 或删除数据卷；任何破坏性清理都必须由操作者确认范围并先完成备份。

```text
[docker compose up]
      |
      +--MySQL healthcheck 通过--> [迁移] --> [BFF / Agent API]
      +--Redis healthcheck 通过-------------> [Dispatcher / Worker]
      |
      +--应用健康---------------------------> [nginx / Web 可用]
```

优雅停止时 nginx/BFF 先不接收新请求；Dispatcher 停止领取新 Outbox；Worker 完成当前短写入、停止续租并让未完成 Run 可恢复。Compose 停止宽限期应长于一次草稿刷新，但无需等待完整模型超时。

## 健康与就绪

| 组件 | 健康含义 | 失效影响 |
| --- | --- | --- |
| MySQL | `mysqladmin ping` 且迁移版本正确 | 所有持久业务暂停 |
| Redis | `PING` | 新任务和实时 Delta 暂停，MySQL 事实仍在 |
| BFF | 进程可用且安全配置有效 | 登录和所有浏览器 API 不可用 |
| Agent API | 进程、数据库连接和迁移可用 | 会话/Run API 不可用 |
| Dispatcher | 最近轮询时间在阈值内 | Run 停留 queued |
| Worker | Celery heartbeat 与租约推进 | 已排队 Run 等待/恢复 |
| Web/nginx | 静态资源和反代可用 | 页面不可访问 |

存活检查不能依赖外部 Anthropic，否则供应商故障会引发本服务重启风暴。Provider 健康单独展示，且不得发送用户内容。

## 配置与密钥

`.env.example` 仅是键名和不安全示例。生产至少轮换：MySQL 密码、`SESSION_SECRET`、`INTERNAL_JWT_SECRET`、Anthropic Key。密钥通过部署平台注入，不构建进镜像、不放入 `VITE_*`、不写日志或错误事件。`COOKIE_SECURE=true` 且 `ALLOWED_ORIGINS` 使用实际 HTTPS Origin。

内部 JWT 密钥轮换当前需要滚动重启 BFF 与 Agent API；重启窗口内旧 JWT 最多 60 秒失效，不影响浏览器 Session。Session Secret 轮换会使现有会话失效，应安排维护提示。

## 管理员初始化

```bash
ADMIN_PASSWORD='请替换为至少12位强密码' docker compose run --rm -e ADMIN_PASSWORD bff pnpm cli:create-admin -- --username admin
```

当前CLI从 `ADMIN_PASSWORD` 环境变量读取密码，不回显密码或哈希；不要把密码写入仓库脚本或Shell历史。后续将补充标准输入交互方式。CLI 对密码做 Argon2id 哈希，仅输出用户ID、用户名和结果。首次初始化完成后，限制执行Compose命令的主机权限即是管理面安全边界。

## 日志与诊断

使用结构化日志并贯穿 `request_id`、`run_id`、`thread_id`、`outbox_id`、`worker_id` 和规范化 `error_code`。以下内容必须脱敏或完全禁止：

- 密码、Session Cookie、CSRF Token、内部 JWT。
- `Authorization`、模型 API Key、数据库连接串密码。
- 用户消息正文、模型完整回复和 DLP 命中原文。
- Provider 原始错误中可能回显的请求 Header/Body。

DLP 日志只记录 `rule_id` 与加盐/受控哈希，这是为了能关联重复命中而不能从日志还原秘密。排障时先按 Run ID 查询状态和事件元数据，确需内容时走受控数据库访问，不能临时打开正文日志。

```text
[Run 异常]
    |
    +--查 Agent API 状态/错误码
    +--查生命周期事件 seq 是否连续
    +--查 Outbox 是否 published
    +--查 Worker 租约/所有者
    +--查 Redis 健康与 Stream 保留
    |
    +--禁止输出密钥或用户正文
```

## 常见故障恢复

### Run 长时间 queued

检查 Dispatcher 是否轮询、Outbox 是否到 `next_attempt_at`、Redis 是否可用和 Worker 是否在线。恢复 Redis/进程后等待 Outbox 重试；不要手工把 Run 改成 running。

### Worker 中断

```text
[Worker 消失]
      |
      v
[租约到期] --> [恢复扫描写 Outbox] --> [新 Worker 领取]
                                             |
                                             +--覆盖旧草稿
                                             +--从头调用模型
```

不要同时修改租约和手工重新发布，可能放大重复任务。恢复任务仅应在旧租约过期后领取，并通过 Run 行锁推进状态。

### Redis Stream 丢失

生命周期和草稿仍在 MySQL。客户端重连时服务端生成 Snapshot 覆盖本地草稿；恢复 Redis 后只发布新 Delta，不尝试根据不完整信息伪造旧 Delta。

### 模型超时或限流

Run 进入 `failed` 并保留安全错误码和已有草稿。确认 Provider 配置、外部状态和限额；本轮不会在同一次流中透明重试，用户显式重新发送会创建新 Run。

### 取消卡在 cancelling

检查 Worker 和租约。取消信号丢失不应永久阻塞：Worker 每块查数据库，崩溃后恢复任务看到 cancelling 会直接完成 cancelled。修复前不能把它标为 succeeded。

## 备份与恢复

迭代一至少定期备份 MySQL，并验证恢复到隔离环境。Redis 不作为持久事实备份；恢复后 queued/running/cancelling Run 通过租约/扫描重新评估，浏览器由 Snapshot 恢复。备份必须加密并执行与用户内容相同的访问控制和保留策略。

```text
[停止写入或取得一致快照]
          |
          v
[备份 MySQL + 记录迁移版本]
          |
          v
[隔离环境恢复] --> [校验行数/约束] --> [启动应用并做聊天冒烟测试]
```

本轮未交付自动化生产备份编排和时间点恢复，正式上线前必须补齐并演练。

## 容量与保留

本地 Worker 并发固定 2；提高前先测 Provider 连接、MySQL 写放大和 Redis Stream 内存。Delta 按时间/长度裁剪，MySQL 生命周期事件按审计策略保留。通过 `docker system df` 观察占用，以 15GB 内为目标；只删除明确可重建的项目镜像或测试数据，绝不自动清理其他项目资源。

## 发布与回滚

镜像用不可变版本标签并先迁移后滚动服务。数据库变更优先采用向前/向后兼容的扩展-迁移-收缩步骤。回滚应用前确认旧版本能读取当前 Schema 与事件；事件信封新增类型由客户端忽略，破坏语义的变更必须升级 `schema_version`。
