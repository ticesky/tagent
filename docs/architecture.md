# 系统架构

## 架构目标

当前阶段交付一个单 Agent 聊天纵向切片：浏览器经 BFF 完成本地认证，FastAPI 以事务创建消息与 Run，Dispatcher 通过 Outbox 至少一次投递，Worker 用租约与 LangGraph 执行 Skill 匹配、工具/MCP 调用和模型生成，页面通过 SSE 实时展示并能在断线、刷新、取消和 Worker 中断后恢复。

当前已实现内置工具、`stdio` / `streamable_http` MCP 客户端、MCP 企业管理增强、`system` / `org` / `user` 三类 Skill 运行时、Skill 简化管理、长期记忆、短期摘要、上下文压缩和历史原文精确检索；仍刻意不实现多 Agent 管理、复杂审批流和 RAG。系统继续保留稳定事件信封、固定 `agent_key`、`runtime_version`、Checkpoint 和 Future Event 扩展边界，后续模块不需要推翻现有数据面。

## 服务边界

```text
                         公开网络边界
                              |
                        [nginx :8080]
                          |         |
                          v         v
                     [React]     [Node BFF]
                                      |
                          短期内部 JWT（60秒）
                                      |
                                      v
                                [FastAPI]
                                      |
                         +------------+------------+
                         |                         |
                         v                         v
                    [MySQL 8.4]              [Redis 8]
                         |                         |
                         v                         v
                   [Dispatcher] ------------> [Celery]
                                                   |
                                                   v
                                              [Worker x2]
                                                   |
                                                   v
                         [LangGraph / Memory / History / Skill / Tool / MCP]
                                                   |
                                                   v
                                              [Provider]
```

- `web`：只拥有交互状态，不拥有认证凭据和业务事实。
- `bff`：拥有用户、Session、CSRF 和浏览器安全边界；代理 Python API/SSE。当前首轮以启动时建表保证空环境可运行，正式数据库演进后续改为版本化迁移。
- `agent-api`：拥有会话、消息、Run、事件和 Outbox 领域规则。
- `agent-dispatcher`：把 MySQL Outbox 可靠发布到 Celery，并扫描过期租约。
- `agent-worker`：执行图、Provider、草稿、Checkpoint、取消与终态。
- MySQL 是持久事实来源；Redis 只承载任务、实时 Delta 和取消加速信号。

## 端到端正常流程

```text
[React]
   |
   | POST /runs
   v
[Node BFF] ---> [FastAPI] ---> [MySQL事务]
                                  |  消息
                                  |  Run
                                  |  Outbox
                                  v
                              [Dispatcher]
                                  |
                                  v
                           [Celery Worker]
                                  |
                         [LangGraph Runtime]
                                  |
                     v
                     [Memory Context]
                                  |
                                  v
                    [History Retrieval]
                                  |
                                  v
                     [Skill Context]
                                  |
                     +------------+------------+
                     |                         |
                     v                         v
              [工具 / MCP Server]       [Claude兼容API]
                     |                         |
                     +------------+------------+
                                  |
                                  v
                           [MySQL草稿/事件]
                                               |
                                               v
                                         [Redis Stream]
                                               |
                                               v
                                      [SSE -> React]
```

默认 `MODEL_PROVIDER=mock`，因此不配置外部密钥也能完成全链路；MCP 可从数据库和环境变量加载，Skill 默认从 `skills/` 目录和 `skill_packages` 表加载，记忆、摘要和历史检索派生索引保存在 MySQL。

## 失败、取消与恢复

```text
[浏览器断线] --Last-Event-ID--> [SSE 重放]
       |                              |游标过期
       |                              v
       +------------------------ [MySQL Snapshot]

[用户停止] --> [Run cancelling] --> [Redis 取消信号]
                                      |
                                      v
                               [Worker 停止流]
                                      |
                                      +--保留草稿
                                      +--Run cancelled
                                      +--不发送 completed

[Worker 中断] --> [租约过期] --> [Dispatcher 重投]
                                      |
                                      +--覆盖旧草稿
                                      +--从头生成
```

## 信任与安全边界

浏览器输入、任务消息、模型响应和外部 Endpoint 响应均不可信。BFF 校验 Session、CSRF 和 Origin；Agent API 不能信任 BFF 已做所有权校验，必须根据内部 JWT `sub` 再查资源；Worker 不信任 Celery payload，只用 Run ID 重新读数据库。

```text
[不可信浏览器]
       | Cookie + CSRF + Origin
       v
[BFF 信任边界]
       | 60秒 JWT，受众固定
       v
[领域边界] --user_id 校验--> [MySQL]
       |
       | 仅 run_id
       v
[任务边界] --状态/租约校验--> [Runtime]
       |
       | Egress Guard + Memory/Skill/Tool DLP + MCP SSRF Guard
       v
[外部模型 / MCP 边界]
```

日志和事件严禁出现密码、Session/CSRF Token、内部 JWT、模型密钥、数据库连接串和 DLP 命中原文。Egress Guard 命中只保存规则编号与内容哈希。

## 一致性与投递语义

- 创建消息、Run、`run.queued` 与 Outbox 在同一 MySQL 事务。
- 每个 Thread 通过行锁及 `active_run_id` 只允许一个活动 Run。
- 创建接口以稳定幂等键和客户端消息 ID 防重。
- Outbox/Celery 是至少一次投递；Run 状态、租约和行锁实现单次有效写入。
- 生命周期与 Snapshot 以 MySQL 为准；实时 Delta 可丢失但可由草稿恢复。
- 工具、MCP 和 Skill 状态事件先落 MySQL，再发布 Redis；高频 Delta 仍只把 MySQL 草稿作为恢复事实来源。
- 长期记忆按用户隔离，删除后不再注入；会话摘要覆盖写入，不删除完整历史消息。
- 历史原文索引由 `messages` 和工具完成事件派生，默认只检索当前 Thread 的 active 片段。
- Run 内 `seq` 单调递增，前端按 `run_id + seq` 去重。

## 部署拓扑与资源约束

Compose 默认启动 `web`、`bff`、`agent-api`、`agent-worker`、`agent-dispatcher`、`mysql`、`redis`。镜像使用固定大版本、多阶段构建和非 root 用户；基础镜像提供 amd64/arm64 manifest，适配 Apple Silicon。Worker 默认并发 2，不启动额外监控栈，项目镜像、依赖和开发数据以 15GB 内为目标。

MySQL 健康后 API 才迁移/启动；Redis 健康后任务进程才启动。所有服务接收 `SIGTERM`，先停止接受新工作，再在 Compose 的停止宽限期内关闭连接或归还任务。详见 [运维手册](operations.md) 和各 [模块设计](modules/)。
