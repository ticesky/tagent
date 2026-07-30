# TAgent

TAgent 是可在本机 Docker Compose 运行的单 Agent 平台。本阶段提供本地账号登录、会话、Mock/Claude 兼容模型流式回复、停止生成、断线恢复、内置工具、MCP 工具与企业管理增强、`system` / `org` / `user` 三类 Skill 运行时与简化管理、长期记忆、短期摘要和上下文压缩；RAG 将在后续迭代实现。默认 Mock 模式无需外部模型密钥。

```text
用户登录 -> 新建会话 -> 发送消息 -> 创建 Run
                                      |
                                      v
                    记忆压缩 / Skill / 工具 / MCP
                                      |
                                      v
                             LangGraph 调用模型
                                      |
                                      v
                         SSE 流式推送 -> 页面展示
```

## 快速启动

```bash
cp .env.example .env
# 先把 .env 中所有 change-me 值替换为随机值
docker compose up --build -d
ADMIN_PASSWORD='请替换为至少12位强密码' docker compose run --rm -e ADMIN_PASSWORD bff pnpm cli:create-admin -- --username admin
```

访问 `http://localhost:8080`。`.env.example` 的 `change-me` 仅是本地提示，生产环境严禁沿用示例密码或密钥。

## 验证

```bash
make lint
make typecheck
make test
make compose-check
make build
make verify
```

Playwright 端到端测试依赖浏览器环境，当前本机开发可按需单独执行 `make test-e2e`，不包含在默认 `make verify` 中。

`docker compose down` 默认保留数据卷；项目不会自动运行任何破坏性 Docker 清理。架构、模块设计、开发和运维说明见 [文档索引](docs/README.md)。

## 工程结构

```text
apps/web             React 聊天界面
apps/bff             NestJS/Fastify 认证与同源代理
apps/agent-api       FastAPI 会话、消息、Run 与 SSE
apps/agent-worker    Celery、LangGraph、Provider 与 Dispatcher
packages/            TypeScript API/事件契约
infra/               nginx、MySQL 与 Compose 配置
docs/                中文架构、模块、测试和运维文档
```
