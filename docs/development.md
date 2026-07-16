# 本地开发指南

## 前置条件

- Docker Desktop 或兼容的 Docker Engine，支持 Compose v2。
- Node.js 24 LTS、Corepack 与 pnpm 11.9.0（仅宿主机开发需要）。
- Python 3.12 与 uv（仅宿主机开发需要）。
- 建议至少 8GB 可用内存；默认 Worker 并发为 2，适合 16GB Apple Silicon 开发机。

仓库用 `.nvmrc` 和 `package.json#engines` 固定 Node 24，用 `.python-version` 与 `pyproject.toml` 固定 Python 3.12。依赖使用精确版本；升级时同时更新锁文件并运行全量验证。

## 首次启动

```bash
cp .env.example .env
docker compose up --build -d
ADMIN_PASSWORD='请替换为至少12位强密码' docker compose run --rm -e ADMIN_PASSWORD bff pnpm cli:create-admin -- --username admin
```

CLI 会安全地读取密码或要求参数；不要把真实密码放入 Shell 历史、仓库或 Compose 文件。服务健康后打开 `http://localhost:8080`。默认 Mock Provider 无需 Anthropic Key。

```text
[复制环境文件]
      |
      v
[Compose 构建/启动]
      |
      +--MySQL 健康--> [迁移完成]
      +--Redis 健康--> [Dispatcher/Worker]
      |
      v
[CLI 创建管理员] --> [浏览器登录] --> [创建会话并聊天]
```

## 宿主机开发

安装依赖：

```bash
corepack enable
pnpm install
uv sync --all-packages --all-groups
```

基础设施仍建议用 Compose 启动，再分别运行前端/Node 与 Python 服务。宿主机连接数据库时，把服务名 `mysql`、`redis` 改为 `127.0.0.1`，或使用项目提供的开发覆盖配置。

```bash
pnpm dev
uv run uvicorn tagent_agent_api.main:app --reload --port 8000
uv run celery -A tagent_agent_worker.tasks.celery_app worker --concurrency=2
uv run python -m tagent_agent_worker.dispatcher
```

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
- `403 CSRF_INVALID`：确认先获取 CSRF，改变状态请求带 Header，Origin 与端口完全匹配。
- `409 RUN_ACTIVE`：恢复 `active_run_id` 对应的 SSE，不要生成新幂等键循环重试。
- 一直 `queued`：检查 Dispatcher、Outbox 的 `next_attempt_at` 与 Redis 健康。
- Worker 重投后文本重复：这是租约或草稿覆盖缺陷，不能靠前端字符串去重掩盖。
