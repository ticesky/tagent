# MCP 模块

## 1. 模块目标与不负责的范围

本模块提供通用 MCP 客户端能力，让 Agent Worker 可以发现和调用外部 MCP Server 暴露的工具。当前支持 `stdio` 与 `streamable_http` 两类传输，覆盖 `initialize`、`notifications/initialized`、`tools/list`、`tools/call` 的基础协议闭环。它负责连接、会话头、JSON-RPC 错误映射、工具结果规范化和安全执行边界；不负责 MCP Server 的安装、凭据轮换、UI 管理、SSRF 完整防护和人工审批 API。

## 2. 主要组件及依赖关系

- `apps/agent-worker/src/tagent_agent_worker/mcp.py`：MCP 配置解析、stdio 客户端、streamable HTTP 客户端、工具发现和调用。
- `apps/agent-worker/src/tagent_agent_worker/tools.py`：把 MCP 工具包装成统一 `ToolCall` 与 `ToolResult`。
- `apps/agent-worker/src/tagent_agent_worker/tasks.py`：复用 `tool.*`、审批、DLP、取消和终态处理。
- Redis Stream：实时推送 MCP 工具状态。
- MySQL `run_events`：持久化工具状态和失败原因。

## 3. API 或内部接口

配置入口：

```text
MCP_ENABLED=true
MCP_SERVERS_JSON=[...]
```

MCP JSON 配置示例：

```json
[
  {
    "name": "local_math",
    "transport": "stdio",
    "command": "python",
    "args": ["-m", "my_mcp_server"],
    "cwd": "/app",
    "env": {"SAFE_TOKEN": "只放该Server需要的值"},
    "inherit_env": false,
    "timeout_seconds": 10,
    "risk_level": "low"
  },
  {
    "name": "remote_docs",
    "transport": "streamable_http",
    "url": "https://mcp.example.com/mcp",
    "headers": {"Authorization": "Bearer ${由部署注入}"},
    "timeout_seconds": 10,
    "risk_level": "medium"
  }
]
```

内部接口：

```text
load_mcp_server_configs(raw_json) -> dict[name, McpServerConfig]
list_mcp_tools(raw_json) -> list[McpToolDescriptor]
call_mcp_tool(raw_json, server_name, tool_name, arguments) -> str
```

首轮开发调试可以用显式指令触发：

```text
{{mcp:server_name.tool_name {"arg": "value"}}}
```

或等价写法：

```text
{{tool:mcp server="server_name" name="tool_name" arguments={"arg":"value"}}}
```

## 4. 数据模型和状态机

MCP Server 不落独立业务表，配置由环境注入；调用事实落在已有 Run 事件中。

```text
[未连接]
    |
    +--initialize
    v
[已初始化]
    |
    +--notifications/initialized
    v
[可调用]
    |
    +--tools/list ----> [工具描述]
    |
    +--tools/call ----> [工具结果]
```

工具状态仍沿用统一事件：

```text
tool.requested -> tool.started -> tool.completed
                              |
                              +-> tool.failed
```

## 5. 正常流程字符图

```text
[用户消息含 MCP 指令]
          |
          v
[Tool Detector]
          |
          +--生成 ToolCall(source=mcp, server, tool)
          v
[tool.requested]
          |
          +--低风险自动执行 / 中高风险审批阻断
          v
[tool.started]
          |
          +-------------------+
          |                   |
          v                   v
   [stdio MCP]        [streamable_http MCP]
          |                   |
          +---------+---------+
                    |
                    v
              [tools/call result]
                    |
             DLP 检查结果文本
                    |
                    v
             [tool.completed]
                    |
                    v
             [结果回灌模型上下文]
```

## 6. 失败、取消和恢复流程字符图

```text
[tool.started]
    +--配置错误---------> [tool.failed: MCP_CONFIG_INVALID] -> [run.failed]
    +--Server 不存在----> [tool.failed: MCP_SERVER_NOT_FOUND] -> [run.failed]
    +--连接失败---------> [tool.failed: MCP_CONNECTION_FAILED] -> [run.failed]
    +--协议错误---------> [tool.failed: MCP_PROTOCOL_ERROR] -> [run.failed]
    +--HTTP错误---------> [tool.failed: MCP_HTTP_ERROR] -> [run.failed]
    +--超时-------------> [tool.failed: MCP_TIMEOUT] -> [run.failed]
    +--工具返回失败-----> [tool.failed: MCP_TOOL_FAILED] -> [run.failed]
    +--结果命中DLP------> [tool.failed: TOOL_DLP_BLOCKED] -> [run.failed]

[取消信号]
    |
    +--工具调用前发现----> [run.cancelled]
    +--工具调用后发现----> [不再调用模型，run.cancelled]
```

恢复时不会从 MCP 中间状态续接；重复投递领取租约后会重新执行工具，并覆盖旧草稿。由于 `tool_call_id` 由 `run_id + server + tool + arguments` 稳定派生，审计侧可以识别同一次逻辑调用。

## 7. 权限、安全、并发和幂等规则

- `stdio` 使用 `create_subprocess_exec(command, *args)`，禁止 shell 拼接，避免命令注入。
- 默认不把全部环境变量传给 stdio MCP；只保留 `PATH`、`HOME`、语言和证书变量，并合并配置中的 `env`。如需完整继承必须显式 `inherit_env=true`。
- `streamable_http` URL 不能内嵌用户名密码；生产环境应只允许管理员配置的 HTTPS 地址。
- MCP 配置、headers 和工具参数不得写入前端错误；事件中只放安全预览。
- MCP 工具默认 `risk_level=medium`，没有人工审批接口时会被审批阻断；只有配置为 `low` 才自动执行。
- 工具结果回灌模型前必须做 DLP；命中只记录规则编号与内容哈希。
- 每次工具调用受 `TOOL_TIMEOUT_SECONDS` 和 server 自身 `timeout_seconds` 双重限制。

## 8. 配置项

| 配置 | 默认值 | 说明 |
| --- | --- | --- |
| `MCP_ENABLED` | `true` | 是否启用 MCP 工具识别与调用 |
| `MCP_SERVERS_JSON` | `[]` | MCP Server 数组配置 |
| `TOOL_TIMEOUT_SECONDS` | `10` | 平台侧工具调用总超时 |
| `TOOL_REQUIRE_APPROVAL` | `false` | 强制所有工具审批阻断 |

## 9. 测试场景

- 配置解析支持 `stdio` 和 `streamable_http`。
- stdio 真子进程完成 `initialize`、`tools/list` 和 `tools/call`。
- streamable HTTP 支持 JSON 响应、SSE `data:` 响应和 `Mcp-Session-Id`。
- JSON-RPC error、HTTP 4xx/5xx、超时和连接失败映射为稳定错误码。
- MCP 工具返回敏感内容时被 DLP 阻断且不记录原文。
- 配置中 `risk_level=medium/high` 时触发审批阻断。

## 10. 当前限制和后续扩展点

当前 MCP 调用是短会话模式：每次发现或调用都会初始化一次 MCP Server，胜在隔离和实现简单；后续可增加长连接池、server 健康缓存、工具列表缓存、SSRF 白名单、熔断、凭据托管、管理员 UI 和人工审批 API。
