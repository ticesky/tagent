# TAgent 文档索引

本目录是工程说明和详细模块设计的唯一来源。应用目录只保留职责、启动方式和链接，避免设计内容重复维护。所有说明使用中文；协议标识、代码符号、数据库字段、错误码和事件名保持英文。

## 总览

- [系统架构](architecture.md)：服务边界、端到端链路、信任边界与一致性。
- [本地开发](development.md)：环境、启动、质量命令、迁移与修改规则。
- [测试策略](testing.md)：自动化分层、故障注入、契约与验收。
- [运维手册](operations.md)：健康、配置、恢复、备份、容量与发布。

## 归档

- [企业版 Agent 差距归档](archive/enterprise-agent-gap.md)：按 2026-07-30 快照对照最初企业版目标、当前实现和后续差距。
- [开发迁移交接记录](archive/development-handoff-2026-07-30.md)：迁移到新电脑继续开发时的上下文、关键取舍和验证入口。

## 模块设计

- [本地认证](modules/authentication.md)
- [会话、消息与 Run](modules/conversation-and-run.md)
- [Agent 运行时](modules/agent-runtime.md)
- [工具执行](modules/tool-execution.md)
- [MCP](modules/mcp.md)
- [MCP 企业增强](modules/mcp-enterprise.md)
- [Skill 运行时](modules/skill-runtime.md)
- [Skill 简化管理](modules/skill-management.md)
- [记忆与上下文压缩](modules/memory-and-context.md)
- [历史原文精确检索](modules/history-retrieval.md)
- [模型 Provider](modules/model-provider.md)
- [SSE 事件](modules/sse-events.md)
- [Web 聊天](modules/web-chat.md)
- [任务投递](modules/task-dispatch.md)

每篇模块文档均包含目标/非目标、组件、接口、数据与状态机、正常及失败字符图、安全/并发/幂等、配置、测试与扩展点。改变功能、接口或状态时，代码与对应 Markdown 必须在同一轮提交。
