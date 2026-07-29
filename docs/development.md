# 本地开发指南

## 前置条件

- Docker Desktop 或兼容的 Docker Engine，支持 Compose v2。
- Node.js 24 LTS、Corepack 与 pnpm 10.33.0（仅宿主机开发需要）。
- Python 3.12 与 uv（仅宿主机开发需要）。
- 建议至少 8GB 可用内存；默认 Worker 并发为 2，适合 16GB Apple Silicon 开发机。

仓库用 `.nvmrc` 和 `package.json#engines` 固定 Node 24，用 `.python-version` 与 `pyproject.toml` 固定 Python 3.12。依赖使用精确版本；升级时同时更新锁文件并运行全量验证。

## 开发模式选择

本项目本地开发有两种模式，二者不要混跑：

```text
模式 A：Docker 全量运行
  web / bff / agent-api / worker / dispatcher / mysql / redis 全部在 Docker
  适合：首次验证、演示、确认端到端链路是否正常
  访问：http://localhost:8080

模式 B：Mac 宿主机混合开发
  mysql / redis 在 Docker，其他应用在 Mac 终端直接运行
  适合：日常开发、断点调试、热更新、看本机日志
  访问：http://localhost:5173
```

如果只是想确认项目能不能跑通，先用模式 A。需要改代码时，再切到模式 B。

## 模式 A：Docker 全量运行

复制环境文件并替换本地密码、密钥：

```bash
cp .env.example .env
```

默认 Mock 模型即可完整跑通。如果要验证真实模型，把 `.env` 中模型配置改为：

```bash
MODEL_PROVIDER=anthropic
ANTHROPIC_BASE_URL=你的真实base_url
ANTHROPIC_API_KEY=你的真实key
ANTHROPIC_MODEL=Claude Sonnet 4.6
```

如果要验证阶段 1 的工具循环，可以在聊天里发类似下面的消息：

```text
请计算 1+2*3
```

或显式走内置工具指令：

```text
{{tool:calculator expression="1+2*3"}}
```

启动全部服务：

```bash
docker compose up --build -d
```

创建管理员。CLI 会安全地读取密码或要求参数；不要把真实密码提交到仓库：

```bash
ADMIN_PASSWORD='请替换为至少12位强密码' docker compose run --rm -e ADMIN_PASSWORD bff pnpm cli:create-admin -- --username admin
```

访问：

```text
http://localhost:8080
```

全量 Docker 模式流程：

```text
[docker compose up]
       |
       +--[mysql / redis]
       |
       +--[agent-api / worker / dispatcher]
       |
       +--[bff / web]
              |
              v
       [浏览器访问 8080]
```

常用命令：

```bash
docker compose ps
docker compose logs -f bff agent-api agent-worker agent-dispatcher
docker compose stop
```

## 模式 B：Mac 宿主机混合开发

宿主机混合开发不是另一套独立概念，它就是日常 Mac 开发模式：Docker 只保留 MySQL 和 Redis，Web、BFF、Agent API、Worker、Dispatcher 都在 Mac 终端中运行。

先安装本机依赖：

```bash
corepack enable
corepack prepare pnpm@10.33.0 --activate
pnpm install
uv sync --all-packages --all-groups
```

如果你刚从模式 A 切过来，先停掉 Docker 里的应用服务，避免 Docker Worker 和本机 Worker 抢同一个队列：

```bash
docker compose stop web bff agent-api agent-worker agent-dispatcher
```

保留并启动基础设施：

```bash
docker compose up -d mysql redis
```

确认 MySQL 和 Redis 的端口映射可从 Mac 访问。建议保留这个 `compose.override.yaml`：

```yaml
services:
  mysql:
    ports:
      - "3306:3306"

  redis:
    ports:
      - "6379:6379"
```

如果之前已经创建了 `compose.override.yaml`，执行一次下面命令让端口映射生效：

```bash
docker compose up -d mysql redis
```

把根目录 `.env` 改成本机开发地址。关键点：Mac 进程不能访问 Docker 内部服务名 `mysql`，必须用 `127.0.0.1`：

```bash
DATABASE_URL=mysql+asyncmy://tagent:你的mysql密码@127.0.0.1:3306/agent
PLATFORM_DATABASE_URL=mysql://tagent:你的mysql密码@127.0.0.1:3306/platform
REDIS_URL=redis://127.0.0.1:6379/1
CELERY_BROKER_URL=redis://127.0.0.1:6379/0
AGENT_API_URL=http://127.0.0.1:8000
ALLOWED_ORIGINS=http://localhost:5173,http://127.0.0.1:5173,http://localhost:8080,http://127.0.0.1:8080,http://[::1]:8080
MODEL_PROVIDER=anthropic
ANTHROPIC_BASE_URL=你的真实base_url
ANTHROPIC_API_KEY=你的真实key
ANTHROPIC_MODEL=Claude Sonnet 4.6
```

分 4 个终端启动应用服务。

终端 1：Web + BFF

```bash
pnpm dev
```

终端 2：Agent API

```bash
uv run uvicorn tagent_agent_api.main:app --reload --reload-dir apps/agent-api/src --port 8000
```

终端 3：Agent Worker

```bash
uv run celery -A tagent_agent_worker.tasks.celery_app worker --concurrency=2
```

终端 4：Dispatcher

```bash
uv run python -m tagent_agent_worker.dispatcher
```

如果管理员还没创建，本机模式下执行一次：

```bash
ADMIN_PASSWORD='caozhong123456' pnpm --filter @tagent/bff cli:create-admin -- --username admin
```

访问：

```text
http://localhost:5173
```

混合开发模式流程：

```text
[Docker mysql / redis]
          |
          +<------ Mac: agent-api
          |
          +<------ Mac: agent-worker
          |
          +<------ Mac: dispatcher

[Browser 5173] --> [Mac: web] --> [Mac: bff 3000] --> [Mac: agent-api 8000]
```

说明：

- `pnpm dev` 默认会启动 `web` 和 `bff`，前端地址是 `http://localhost:5173`
- BFF 会自动读取仓库根目录 `.env`，本机调试时不用额外 `export`
- Python 侧的 Agent API 和 Worker 也会读取 `.env`
- 混合开发时不要同时启动 Docker 里的 `web`、`bff`、`agent-api`、`agent-worker`、`agent-dispatcher`
- 如果 `uvicorn` 仍然报 `Can't connect to MySQL server on 'mysql'`，说明 `.env` 里还有 `@mysql:3306`
- 如果 `docker compose ps` 里 MySQL/Redis 没有 `0.0.0.0:3306->3306` 和 `0.0.0.0:6379->6379`，说明端口映射还没生效
- 如果 `http://localhost:5173/api/v1/auth/csrf` 返回 500，先确认 BFF 是否监听 `3000`：`lsof -nP -iTCP:3000 -sTCP:LISTEN`。`5173` 只是 Vite 代理，真正处理认证接口的是 BFF。

实际包入口以各应用 README 为准：

- [Web](../apps/web/README.md)
- [BFF](../apps/bff/README.md)
- [Agent API](../apps/agent-api/README.md)
- [Agent Worker](../apps/agent-worker/README.md)

## 统一质量命令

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

`make verify` 覆盖 TypeScript/Python Lint、类型检查、单元测试、契约一致性、Compose 配置和镜像构建。集成与 Playwright 依赖已启动的真实 MySQL、Redis 和完整服务，单独执行以便快速本地循环。

阶段 0 收口时不运行 `make test-e2e`，先使用组件测试和真实 MySQL/Redis 集成测试验证刷新恢复、取消、SSE 和任务投递。Playwright 等浏览器环境稳定后再作为后续纵向验收补齐。

## 修改规则

1. 先确定所属边界，避免 BFF 重复领域逻辑或 Worker 直接信任浏览器数据。
2. 新增/修改 API 时同步更新 OpenAPI 生成类型；新增/修改事件时同步更新事件 Schema、Reducer 和契约测试。
3. 功能、接口或状态改变时，在同一修改中更新 `docs/modules/*.md`；模块文档是详细设计唯一来源。
4. 说明、注释、Docstring、测试名称、配置说明和用户错误使用中文；协议字段、类名、函数名、错误码和事件名用英文。
5. 事务、锁、幂等、SSE 游标/Snapshot、Worker 租约/恢复、DLP 及框架兼容处理必须说明“为什么”。
6. 不提交 `.env`、密钥、真实用户内容、数据库数据卷、测试报告和构建产物。

## 数据库迁移

迁移应由单独的一次性命令执行，服务启动前等待其成功；多个 API 副本不能各自无锁执行破坏性 DDL。开发中创建迁移后检查升级和降级路径，生产禁止应用启动时自动改表。

```text
[修改 ORM 模型] --> [生成迁移] --> [人工审查 SQL]
                                           |
                                           +--升级空库测试
                                           +--升级已有库测试
                                           +--必要时降级测试
```

## 测试数据与故障注入

Mock Provider 可通过延迟、指定块失败和中断配置验证 UI 与 Runtime。集成测试为每个用例创建独立用户/会话并在结束时清理自身数据；不要运行破坏性 Docker 清理命令。Worker 中断测试只停止测试容器，等待租约过期后验证草稿覆盖，不能假设 Token 级续写。

## 常见问题

- `401`：先检查 Session 是否空闲/绝对过期，不要打印 Cookie。
- `403 CSRF_INVALID` 或 `来源校验失败`：确认先获取 CSRF，改变状态请求带 Header，浏览器地址的 Origin 已包含在 `ALLOWED_ORIGINS`，例如本地同时配置 `localhost:8080` 和 `127.0.0.1:8080`。
- `409 RUN_ACTIVE`：恢复 `active_run_id` 对应的 SSE，不要生成新幂等键循环重试。
- 一直 `queued`：检查 Dispatcher、Outbox 的 `next_attempt_at` 与 Redis 健康。
- Worker 重投后文本重复：这是租约或草稿覆盖缺陷，不能靠前端字符串去重掩盖。
