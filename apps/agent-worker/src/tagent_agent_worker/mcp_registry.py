from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from tagent_agent_api.models import McpCredential, McpServer
from tagent_agent_api.secrets import decrypt_secret

from .config import WorkerSettings


async def build_runtime_mcp_servers_json(
    session: AsyncSession,
    *,
    org_id: str,
    settings: WorkerSettings,
) -> str:
    """把环境变量和数据库 MCP 配置合并成运行时 JSON。

    数据库是企业管理入口的事实来源；环境变量仍保留给本地开发。凭据只在 Worker
    进程内解密并注入，不进入 SSE、Checkpoint 或前端响应。
    """

    servers = _env_servers(settings.mcp_servers_json)
    rows = list(
        await session.scalars(
            select(McpServer).where(McpServer.org_id == org_id, McpServer.status == "active")
        )
    )
    for server in rows:
        credentials = list(
            await session.scalars(
                select(McpCredential).where(McpCredential.server_id == server.id)
            )
        )
        headers = {str(key): str(value) for key, value in (server.headers or {}).items()}
        env = {str(key): str(value) for key, value in (server.env or {}).items()}
        for credential in credentials:
            value = decrypt_secret(credential.encrypted_value, settings.credential_encryption_key)
            if credential.location == "header":
                headers[credential.key_name] = value
            elif credential.location == "env":
                env[credential.key_name] = value
        item: dict[str, Any] = {
            "name": server.name,
            "transport": server.transport,
            "command": server.command,
            "args": server.args or [],
            "cwd": server.cwd,
            "env": env,
            "inherit_env": server.inherit_env,
            "url": server.url,
            "headers": headers,
            "risk_level": server.risk_level,
            "allow_http": settings.mcp_allow_http or server.allow_http,
            "allow_private_hosts": settings.mcp_allow_private_hosts or server.allow_private_hosts,
            "allowed_hosts": server.allowed_hosts or [],
            "pool_max_connections": (
                server.pool_max_connections or settings.mcp_pool_max_connections
            ),
            "pool_idle_seconds": server.pool_idle_seconds or settings.mcp_pool_idle_seconds,
            "tool_cache_ttl_seconds": (
                server.tool_cache_ttl_seconds or settings.mcp_tool_cache_ttl_seconds
            ),
            "circuit_breaker_failures": (
                server.circuit_breaker_failures or settings.mcp_circuit_breaker_failures
            ),
            "circuit_breaker_seconds": (
                server.circuit_breaker_seconds or settings.mcp_circuit_breaker_seconds
            ),
        }
        servers[server.name] = {key: value for key, value in item.items() if value is not None}
    return json.dumps(list(servers.values()), ensure_ascii=False)


def _env_servers(raw_json: str | None) -> dict[str, dict[str, Any]]:
    if not raw_json:
        return {}
    try:
        decoded = json.loads(raw_json)
    except json.JSONDecodeError:
        return {}
    rows = decoded.get("servers") if isinstance(decoded, dict) else decoded
    if not isinstance(rows, list):
        return {}
    result: dict[str, dict[str, Any]] = {}
    for row in rows:
        if isinstance(row, dict) and row.get("name"):
            result[str(row["name"])] = dict(row)
    return result
