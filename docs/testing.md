# 测试策略与验收

## 分层策略

```text
                    [组件/集成测试]
            登录/发送/刷新/停止/退出的核心行为
                            |
              [真实 MySQL + Redis 集成测试]
                事务/Outbox/投递/租约/SSE
                            |
          +-----------------+-----------------+
          |                                   |
   [TypeScript 单元]                    [Python 单元]
  认证/Reducer/契约                 领域/Provider/Runtime
```

单元测试提供快速确定性反馈；只有真实 MySQL 能验证行锁、唯一约束、`SKIP LOCKED` 和事务隔离，只有真实 Redis 能验证 Stream 与 Celery 投递。当前阶段 0 不要求 Playwright，先用组件测试、单元测试和真实 MySQL/Redis 集成测试把主链路收口，等环境稳定后再补浏览器级纵向验证。端到端使用默认 Mock Provider，避免网络、费用和外部密钥影响 CI。

## 自动化范围

### BFF

- 正确登录、错误密码统一响应、连续 5 次失败锁定 15 分钟。
- Session 空闲 12 小时、绝对 7 天、吊销、轮换和 Cookie 安全属性。
- CSRF Token 与 Session 绑定，Origin 精确匹配。
- 内部 JWT 签名、受众、60 秒过期和篡改。
- 审计/日志不包含密码、Cookie 或 Token。

### Agent API 与领域

- 会话所有权和所有跨用户访问。
- Run 幂等键、客户端消息 ID 和并发活动 Run。
- 合法/非法状态转换，取消幂等和终态清理。
- 同一事务的消息、Run、事件与 Outbox 原子性。

### Provider 与 Runtime

- Mock Delta、延迟、指定块失败、超时和取消契约。
- DLP 四类阻断，命中时外部调用次数为零且日志无原文。
- 工具解析、calculator 计算、审批阻断、工具超时和工具 DLP。
- MCP stdio、streamable HTTP、会话头、SSE 响应解析和 JSON-RPC 错误映射。
- MCP 凭据加密托管、SSRF 阻断、连接池缓存和熔断。
- Skill 三类加载、覆盖优先级、显式/关键词匹配、DLP 阻断和上下文注入。
- 记忆 CRUD、长期记忆自动抽取、上下文压缩和摘要覆盖。
- 历史原文精确检索的索引抽取、DLP 拒绝、最近消息去重、召回排序和 `history.retrieved` 调试事件。
- 租约竞争、续租、Checkpoint 和草稿阈值。
- Worker 中断后覆盖旧草稿，不拼接两次输出。

### SSE 与 Web

- 重放、重复/乱序、游标过期、Snapshot 覆盖和未知事件。
- `history.retrieved` 可被 Reducer 记录为调试状态，且不影响消息正文。
- 登录、新建会话、发送、流式回复、刷新恢复、停止和退出。
- 登录过期、限流、模型失败和网络异常中文提示。
- LocalStorage/SessionStorage/IndexedDB 不出现认证信息和消息正文。

## 故障测试流程

```text
[创建慢速 Mock Run]
      |
      +--停止 Worker 容器
      |       |
      |       +--确认草稿停止、租约到期
      |
      +--启动 Worker
              |
              +--收到 message.snapshot 覆盖
              +--最终内容没有旧新拼接
```

类似地，停止 Redis 验证 MySQL 草稿继续作为恢复来源；发送 `tool.requested` 后故意触发审批阻断、参数非法、MCP 连接失败或工具超时，验证 `tool.failed` 与 `run.failed` 的顺序；创建命中 DLP 的 Skill 或记忆验证阻断；配置模型超时验证 `run.failed`；让 Dispatcher 在发布确认后、标记前退出验证重复投递被 Worker 吸收。故障测试不得依赖破坏性 Docker 清理。

## 命令

非集成测试默认使用 SQLite 和 Mock 依赖，不要求 Docker。集成测试默认读取 `.env` 中的 `MYSQL_USER`、`MYSQL_PASSWORD`，连接 `127.0.0.1:3306/agent` 与 `127.0.0.1:6379/1`；如需临时覆盖，可设置 `TAGENT_TEST_DATABASE_URL`、`TAGENT_TEST_REDIS_URL` 和 `TAGENT_TEST_CELERY_BROKER_URL`。

```bash
make lint
make typecheck
make test
make test-integration
make compose-check
make build
make test-e2e
make verify
```

阶段 0 验收不执行 `make test-e2e`。CI 建议先并行执行静态检查与单元测试，再启动基础设施跑集成测试，最后构建镜像；Playwright 留到独立环境和后续阶段执行。失败时保留已脱敏日志和 Trace，不保留真实用户数据。

## 契约一致性

FastAPI OpenAPI 是 Python 领域 API 的来源；当前 TypeScript 契约以人工同步和类型检查校验，后续接入生成器后要求生成结果无差异。事件 Schema 在 `packages/event-contracts` 中定义，未知事件必须可解析信封并被旧前端忽略。

```text
[FastAPI OpenAPI] --人工同步/类型检查--> [api-contracts TypeScript]
       |                              |
       +---------CI diff--------------+

[Python 事件样例] --> [JSON 黄金文件] <-- [Zod Schema]
```

## 完成验收

- `docker compose up --build -d` 后所有必要服务健康。
- 无 Anthropic Key 时 Mock 模式可完成聊天。
- 相同幂等键不重复；同会话并发 Run 一个成功、一个 `RUN_ACTIVE`。
- 跨用户 Thread、Run、消息和 SSE 均不可访问。
- 停止后保留部分回复且没有完成事件。
- 工具事件按顺序可见，审批阻断和工具失败都能映射到中文错误。
- MCP 的 stdio 和 streamable HTTP 最小服务都可调用。
- MCP 凭据不回显，SSRF 默认阻断内网，连接池工具列表缓存生效。
- system/org/user 三类 Skill 均可加载并按优先级覆盖。
- 长期记忆可管理，压缩后仍保留当前输入和最近消息。
- 历史原文精确检索只召回 active 片段，DLP 命中片段不入 prompt。
- SSE 断线/刷新恢复，过期游标以 Snapshot 覆盖。
- Worker 中断重投后不拼接旧草稿。
- 阶段 0 的质量命令、镜像构建和集成测试通过；Playwright 在后续阶段补齐。
- 中文文档与代码改动同步，无真实密钥，资源目标低于 15GB。

## 手工冒烟清单

1. 创建管理员，错误登录 5 次验证锁定，再用新测试用户验证正常登录。
2. 新建两个会话，分别发送消息并观察可并行运行。
3. 同一会话快速重复提交，确认只创建一个有效 Run。
4. 生成中刷新页面、断网再联网，确认内容恢复且不重复。
5. 点击停止，确认状态为已停止且内容稳定。
6. 退出后使用后退按钮，确认旧消息不会显示且 API 返回未认证。
