# MCP 企业增强模块

## 1. 模块目标与不负责的范围

本模块把 MCP 从环境变量配置升级为企业可管理能力：管理员管理 Server、凭据加密托管、SSRF 防护、连接池、工具缓存和熔断。本模块不负责 MCP Server 安装、第三方账号开通、复杂人工审批流和跨组织市场。

## 2. 主要组件及依赖关系

- `mcp_servers`：保存 Server 配置、风险等级、安全策略和连接池参数。
- `mcp_credentials`：保存加密后的 header/env 凭据。
- `mcp_tool_cache`：保存 streamable HTTP 探测或 Worker 调用刷新后的工具列表缓存。
- `mcp_audit_events`：保存创建、更新、删除、测试和安全阻断审计。
- Worker `McpConnectionPool`：复用 HTTP/stdio 会话、缓存 `tools/list`、执行熔断。

## 3. API 或内部接口

```text
GET    /api/v1/admin/mcp/servers
POST   /api/v1/admin/mcp/servers
PATCH  /api/v1/admin/mcp/servers/{server_id}
DELETE /api/v1/admin/mcp/servers/{server_id}
POST   /api/v1/admin/mcp/servers/{server_id}/test
GET    /api/v1/admin/mcp/servers/{server_id}/tools
```

Worker 会把数据库配置和 `.env` 的 `MCP_SERVERS_JSON` 合并，同名时数据库配置优先生效。

## 4. 数据模型和状态机

```text
mcp_servers.status:

[disabled] --启用--> [active]
     ^                 |
     |                 +--停用
     |
     +--删除---------- [deleted]

连接池状态:

[idle] --首次调用--> [initialized]
     |                   |
     |                   +--失败累计--> [circuit_open]
     |                   |
     +--空闲超时<-------+
```

## 5. 正常流程字符图

```text
[Admin创建MCP]
     |
     +--SSRF静态校验
     +--凭据加密入库
     v
[Worker工具调用]
     |
     +--读取 mcp_servers
     +--解密 mcp_credentials
     +--SSRF调用前校验
     v
[McpConnectionPool]
     |
     +--复用HTTP session / stdio进程
     +--tools/list TTL缓存
     v
[tools/call]
     |
     v
[tool.completed / tool.failed]
```

## 6. 失败、取消和恢复流程字符图

```text
[MCP调用]
   +--HTTPS/Host/私网校验失败 --> [tool.failed: MCP_*_BLOCKED]
   +--凭据解密失败------------> [tool.failed: MCP_CONFIG_INVALID]
   +--连续失败达到阈值--------> [tool.failed: MCP_CIRCUIT_OPEN]
   +--Worker重试--------------> [重新读取配置并复用/重建连接]
```

## 7. 权限、安全、并发和幂等规则

- 只有 `admin` 可管理 MCP Server。
- API 响应只返回凭据字段名，不返回明文。
- `CREDENTIAL_ENCRYPTION_KEY` 用于本地加密托管，生产应替换为 KMS/Secret Manager。
- streamable HTTP 默认禁止 HTTP、localhost、内网 IP、link-local、metadata 地址和单标签 Docker 服务名。
- `stdio` 仍禁止 shell 拼接，命令和参数分离执行。
- 连接池以配置哈希隔离，配置变化不会复用旧连接。

## 8. 配置项

| 配置 | 默认值 | 说明 |
| --- | --- | --- |
| `MCP_DATABASE_ENABLED` | `true` | 是否加载数据库 MCP |
| `MCP_ALLOW_HTTP` | `false` | 是否全局允许 HTTP |
| `MCP_ALLOW_PRIVATE_HOSTS` | `false` | 是否全局允许私网 Host |
| `CREDENTIAL_ENCRYPTION_KEY` | 本地示例值 | 凭据加密密钥 |
| `MCP_POOL_MAX_CONNECTIONS` | `4` | 单 Server 并发上限 |
| `MCP_POOL_IDLE_SECONDS` | `60` | 空闲连接回收时间 |
| `MCP_TOOL_CACHE_TTL_SECONDS` | `60` | 工具列表缓存 TTL |
| `MCP_CIRCUIT_BREAKER_FAILURES` | `3` | 熔断失败阈值 |
| `MCP_CIRCUIT_BREAKER_SECONDS` | `30` | 熔断持续时间 |

## 9. 测试场景

- 凭据加密保存且 API 不回显明文。
- SSRF 默认阻断 HTTP/127.0.0.1。
- `allow_http` 和 `allow_private_hosts` 可用于本地测试。
- `tools/list` 命中 TTL 缓存。
- 连接失败累计后触发熔断。

## 10. 当前限制和后续扩展点

管理接口的 `/test` 当前会对 streamable HTTP 执行真实 initialize + `tools/list` 探测并刷新 `mcp_tool_cache`；stdio 管理端仍只做配置校验，实际长连接调用由 Worker 池负责。复杂审批、凭据轮换策略和组织级 allowlist 工作台留到后续。
