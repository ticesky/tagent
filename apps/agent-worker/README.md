# Agent Worker

本应用包含 MySQL Outbox Dispatcher、Celery Worker、LangGraph 运行边界、租约与恢复逻辑、
记忆与上下文压缩、历史原文精确检索、Skill 运行时、工具/MCP 循环、MCP 连接池，以及 Mock/LangChain Anthropic 模型 Provider。它不暴露浏览器接口。详细设计见
[任务投递](../../docs/modules/task-dispatch.md)、[Agent 运行时](../../docs/modules/agent-runtime.md)、
[工具执行](../../docs/modules/tool-execution.md)、[MCP](../../docs/modules/mcp.md)、
[MCP 企业增强](../../docs/modules/mcp-enterprise.md)、[Skill 运行时](../../docs/modules/skill-runtime.md)、
[记忆与上下文压缩](../../docs/modules/memory-and-context.md)、[历史原文精确检索](../../docs/modules/history-retrieval.md) 与 [模型 Provider](../../docs/modules/model-provider.md)。

本地启动：

```text
uv run --package tagent-agent-worker celery -A tagent_agent_worker.tasks:celery_app worker --concurrency=2
uv run --package tagent-agent-worker python -m tagent_agent_worker.dispatcher
```
