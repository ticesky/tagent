# Agent API

本应用拥有会话、消息、Run、生命周期事件、Outbox、运行检查点、长期记忆、MCP 管理与 Skill 管理等领域数据，
并在每个接口中使用 BFF 签发的短期内部 JWT 再次校验资源所有权。它不负责浏览器
Session、模型调用或任务消费。详细设计见 [会话与运行](../../docs/modules/conversation-and-run.md)、
[记忆与上下文压缩](../../docs/modules/memory-and-context.md)、[历史原文精确检索](../../docs/modules/history-retrieval.md)、[MCP 企业增强](../../docs/modules/mcp-enterprise.md)、
[Skill 简化管理](../../docs/modules/skill-management.md) 和 [SSE 事件](../../docs/modules/sse-events.md)。

本地启动：

```text
uv run --package tagent-agent-api uvicorn tagent_agent_api.main:app --reload --port 8000
```
