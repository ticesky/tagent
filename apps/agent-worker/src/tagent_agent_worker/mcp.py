from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, cast
from urllib.parse import urlparse

import httpx

from tagent_agent_api.mcp_security import McpSecurityError, validate_mcp_http_url

MCP_PROTOCOL_VERSION = "2025-06-18"
McpTransport = Literal["stdio", "streamable_http"]

_SERVER_NAME_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,80}$")


class McpClientError(RuntimeError):
    """MCP 错误只暴露稳定错误码和安全消息，避免把远端敏感细节打进事件。"""

    def __init__(self, error_code: str, safe_message: str) -> None:
        super().__init__(f"{error_code}:{safe_message}")
        self.error_code = error_code
        self.safe_message = safe_message


@dataclass(frozen=True)
class McpServerConfig:
    name: str
    transport: McpTransport
    command: str | None = None
    args: list[str] = field(default_factory=list)
    cwd: str | None = None
    env: dict[str, str] = field(default_factory=dict)
    inherit_env: bool = False
    url: str | None = None
    headers: dict[str, str] = field(default_factory=dict)
    timeout_seconds: float = 10.0
    enabled: bool = True
    risk_level: Literal["low", "medium", "high"] = "medium"
    allow_http: bool = False
    allow_private_hosts: bool = False
    allowed_hosts: list[str] = field(default_factory=list)
    pool_max_connections: int = 4
    pool_idle_seconds: int = 60
    tool_cache_ttl_seconds: int = 60
    circuit_breaker_failures: int = 3
    circuit_breaker_seconds: int = 30


@dataclass(frozen=True)
class McpToolDescriptor:
    server_name: str
    name: str
    description: str
    input_schema: dict[str, Any]


def load_mcp_server_configs(raw_json: str | None) -> dict[str, McpServerConfig]:
    if not raw_json:
        return {}
    try:
        decoded = json.loads(raw_json)
    except json.JSONDecodeError as exc:
        raise McpClientError("MCP_CONFIG_INVALID", "MCP_SERVERS_JSON 不是合法 JSON") from exc
    rows = decoded.get("servers") if isinstance(decoded, dict) else decoded
    if not isinstance(rows, list):
        raise McpClientError("MCP_CONFIG_INVALID", "MCP_SERVERS_JSON 必须是数组或包含 servers")
    configs: dict[str, McpServerConfig] = {}
    for row in rows:
        if not isinstance(row, dict):
            raise McpClientError("MCP_CONFIG_INVALID", "MCP server 配置必须是对象")
        config = _parse_server_config(row)
        if config.enabled:
            configs[config.name] = config
    return configs


def _parse_server_config(row: Mapping[str, Any]) -> McpServerConfig:
    name = str(row.get("name") or "")
    if not _SERVER_NAME_PATTERN.fullmatch(name):
        raise McpClientError("MCP_CONFIG_INVALID", "MCP server name 只能包含字母数字下划线和短横线")
    transport = str(row.get("transport") or "").lower().replace("-", "_")
    if transport in {"http", "http_streamable"}:
        transport = "streamable_http"
    if transport not in {"stdio", "streamable_http"}:
        raise McpClientError("MCP_CONFIG_INVALID", "MCP transport 必须是 stdio 或 streamable_http")
    timeout_seconds = float(row.get("timeout_seconds") or 10.0)
    if timeout_seconds <= 0 or timeout_seconds > 120:
        raise McpClientError("MCP_CONFIG_INVALID", "MCP timeout_seconds 必须在 0 到 120 秒之间")
    risk_level = str(row.get("risk_level") or "medium")
    if risk_level not in {"low", "medium", "high"}:
        raise McpClientError("MCP_CONFIG_INVALID", "MCP risk_level 不合法")
    if transport == "stdio":
        command = str(row.get("command") or "")
        if not command:
            raise McpClientError("MCP_CONFIG_INVALID", "stdio MCP 缺少 command")
        args = row.get("args") or []
        if not isinstance(args, list) or not all(isinstance(item, str) for item in args):
            raise McpClientError("MCP_CONFIG_INVALID", "stdio MCP args 必须是字符串数组")
        env = row.get("env") or {}
        if not isinstance(env, dict) or not all(
            isinstance(key, str) and isinstance(value, str) for key, value in env.items()
        ):
            raise McpClientError("MCP_CONFIG_INVALID", "stdio MCP env 必须是字符串对象")
        return McpServerConfig(
            name=name,
            transport="stdio",
            command=command,
            args=list(args),
            cwd=str(row["cwd"]) if row.get("cwd") else None,
            env=dict(env),
            inherit_env=bool(row.get("inherit_env", False)),
            timeout_seconds=timeout_seconds,
            enabled=bool(row.get("enabled", True)),
            risk_level=risk_level,  # type: ignore[arg-type]
            pool_max_connections=int(row.get("pool_max_connections") or 4),
            pool_idle_seconds=int(row.get("pool_idle_seconds") or 60),
            tool_cache_ttl_seconds=int(row.get("tool_cache_ttl_seconds") or 60),
            circuit_breaker_failures=int(row.get("circuit_breaker_failures") or 3),
            circuit_breaker_seconds=int(row.get("circuit_breaker_seconds") or 30),
        )

    url = str(row.get("url") or "")
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise McpClientError("MCP_CONFIG_INVALID", "streamable_http MCP url 不合法")
    if parsed.username or parsed.password:
        raise McpClientError("MCP_CONFIG_INVALID", "MCP url 不能内嵌凭据")
    headers = row.get("headers") or {}
    if not isinstance(headers, dict) or not all(
        isinstance(key, str) and isinstance(value, str) for key, value in headers.items()
    ):
        raise McpClientError("MCP_CONFIG_INVALID", "MCP headers 必须是字符串对象")
    return McpServerConfig(
        name=name,
        transport="streamable_http",
        url=url,
        headers=dict(headers),
        timeout_seconds=timeout_seconds,
        enabled=bool(row.get("enabled", True)),
        risk_level=risk_level,  # type: ignore[arg-type]
        allow_http=bool(row.get("allow_http", False)),
        allow_private_hosts=bool(row.get("allow_private_hosts", False)),
        allowed_hosts=[str(item) for item in row.get("allowed_hosts") or []],
        pool_max_connections=int(row.get("pool_max_connections") or 4),
        pool_idle_seconds=int(row.get("pool_idle_seconds") or 60),
        tool_cache_ttl_seconds=int(row.get("tool_cache_ttl_seconds") or 60),
        circuit_breaker_failures=int(row.get("circuit_breaker_failures") or 3),
        circuit_breaker_seconds=int(row.get("circuit_breaker_seconds") or 30),
    )


def mcp_risk_levels(raw_json: str | None) -> dict[str, Literal["low", "medium", "high"]]:
    return {name: config.risk_level for name, config in load_mcp_server_configs(raw_json).items()}


async def list_mcp_tools(raw_json: str | None) -> list[McpToolDescriptor]:
    return await _GLOBAL_POOL.list_tools(raw_json)


async def call_mcp_tool(
    raw_json: str | None,
    server_name: str,
    tool_name: str,
    arguments: Mapping[str, Any],
) -> str:
    return await _GLOBAL_POOL.call_tool(raw_json, server_name, tool_name, arguments)


async def _call_mcp_tool_without_pool(
    raw_json: str | None,
    server_name: str,
    tool_name: str,
    arguments: Mapping[str, Any],
) -> str:
    configs = load_mcp_server_configs(raw_json)
    config = configs.get(server_name)
    if config is None:
        raise McpClientError("MCP_SERVER_NOT_FOUND", f"未找到 MCP Server：{server_name}")
    result = await _call_mcp_method(
        config,
        "tools/call",
        {"name": tool_name, "arguments": dict(arguments)},
    )
    if isinstance(result, dict) and result.get("isError") is True:
        raise McpClientError("MCP_TOOL_FAILED", _extract_mcp_content(result) or "MCP 工具失败")
    return _extract_mcp_content(result)


@dataclass
class _PoolState:
    config: McpServerConfig
    session: Any = None
    initialized: bool = False
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    semaphore: asyncio.Semaphore = field(default_factory=lambda: asyncio.Semaphore(1))
    last_used: float = 0.0
    failure_count: int = 0
    circuit_open_until: float = 0.0
    tools_cache: list[McpToolDescriptor] = field(default_factory=list)
    tools_cache_at: float = 0.0


class McpConnectionPool:
    def __init__(self) -> None:
        self._states: dict[str, _PoolState] = {}
        self._states_lock = asyncio.Lock()

    async def list_tools(self, raw_json: str | None) -> list[McpToolDescriptor]:
        tools: list[McpToolDescriptor] = []
        for config in load_mcp_server_configs(raw_json).values():
            state = await self._state(config)
            now = time.monotonic()
            if state.tools_cache and now - state.tools_cache_at < config.tool_cache_ttl_seconds:
                tools.extend(state.tools_cache)
                continue
            result = await self._request(state, "tools/list", {})
            rows = result.get("tools") if isinstance(result, dict) else None
            if not isinstance(rows, list):
                raise McpClientError("MCP_PROTOCOL_ERROR", "MCP tools/list 返回结构不合法")
            cache: list[McpToolDescriptor] = []
            for row in rows:
                if not isinstance(row, dict):
                    continue
                raw_schema = row.get("inputSchema")
                cache.append(
                    McpToolDescriptor(
                        server_name=config.name,
                        name=str(row.get("name") or ""),
                        description=str(row.get("description") or ""),
                        input_schema=dict(raw_schema) if isinstance(raw_schema, dict) else {},
                    )
                )
            state.tools_cache = cache
            state.tools_cache_at = now
            tools.extend(state.tools_cache)
        return tools

    async def call_tool(
        self,
        raw_json: str | None,
        server_name: str,
        tool_name: str,
        arguments: Mapping[str, Any],
    ) -> str:
        configs = load_mcp_server_configs(raw_json)
        config = configs.get(server_name)
        if config is None:
            raise McpClientError("MCP_SERVER_NOT_FOUND", f"未找到 MCP Server：{server_name}")
        result = await self._request(
            await self._state(config),
            "tools/call",
            {"name": tool_name, "arguments": dict(arguments)},
        )
        if isinstance(result, dict) and result.get("isError") is True:
            raise McpClientError("MCP_TOOL_FAILED", _extract_mcp_content(result) or "MCP 工具失败")
        return _extract_mcp_content(result)

    async def _state(self, config: McpServerConfig) -> _PoolState:
        await self._close_idle()
        key = _config_key(config)
        async with self._states_lock:
            state = self._states.get(key)
            if state is None:
                state = _PoolState(
                    config=config,
                    semaphore=asyncio.Semaphore(max(1, config.pool_max_connections)),
                )
                self._states[key] = state
            return state

    async def _request(
        self, state: _PoolState, method: str, params: Mapping[str, Any]
    ) -> dict[str, Any]:
        now = time.monotonic()
        if state.circuit_open_until > now:
            raise McpClientError("MCP_CIRCUIT_OPEN", "MCP Server 暂时熔断")
        async with state.semaphore:
            async with state.lock:
                try:
                    session = await self._session(state)
                    result = await session.request(method, params)
                    state.failure_count = 0
                    state.last_used = time.monotonic()
                    return cast(dict[str, Any], result)
                except McpClientError:
                    await self._mark_failure(state)
                    raise
                except Exception as exc:  # noqa: BLE001
                    await self._mark_failure(state)
                    raise McpClientError("MCP_CONNECTION_FAILED", "MCP 连接失败") from exc

    async def _session(self, state: _PoolState) -> Any:
        if state.session is not None and state.initialized:
            return state.session
        config = state.config
        if config.transport == "streamable_http":
            try:
                validate_mcp_http_url(
                    config.url or "",
                    allow_http=config.allow_http,
                    allow_private_hosts=config.allow_private_hosts,
                    allowed_hosts=config.allowed_hosts,
                    resolve_dns=False,
                )
            except McpSecurityError as exc:
                raise McpClientError(exc.code, exc.message) from exc
            session: Any = _StreamableHttpMcpSession(config)
        else:
            session = _StdioMcpSession(config)
        await session.__aenter__()
        await session.initialize()
        state.session = session
        state.initialized = True
        state.last_used = time.monotonic()
        return session

    async def _mark_failure(self, state: _PoolState) -> None:
        state.failure_count += 1
        if state.session is not None:
            try:
                await state.session.__aexit__(None, None, None)
            finally:
                state.session = None
                state.initialized = False
        if state.failure_count >= max(1, state.config.circuit_breaker_failures):
            state.circuit_open_until = time.monotonic() + state.config.circuit_breaker_seconds

    async def _close_idle(self) -> None:
        now = time.monotonic()
        for key, state in list(self._states.items()):
            if state.session is None:
                continue
            if now - state.last_used <= state.config.pool_idle_seconds:
                continue
            async with state.lock:
                idle_too_long = now - state.last_used > state.config.pool_idle_seconds
                if state.session is not None and idle_too_long:
                    await state.session.__aexit__(None, None, None)
                    state.session = None
                    state.initialized = False
            if state.session is None and not state.tools_cache:
                self._states.pop(key, None)


def _config_key(config: McpServerConfig) -> str:
    return json.dumps(
        {
            "name": config.name,
            "transport": config.transport,
            "command": config.command,
            "args": config.args,
            "cwd": config.cwd,
            "url": config.url,
            "headers": config.headers,
            "env": config.env,
            "allow_http": config.allow_http,
            "allow_private_hosts": config.allow_private_hosts,
            "allowed_hosts": config.allowed_hosts,
        },
        ensure_ascii=False,
        sort_keys=True,
    )


_GLOBAL_POOL = McpConnectionPool()


async def _call_mcp_method(
    config: McpServerConfig, method: str, params: Mapping[str, Any]
) -> dict[str, Any]:
    if config.transport == "stdio":
        async with _StdioMcpSession(config) as session:
            await session.initialize()
            return await session.request(method, params)
    async with _StreamableHttpMcpSession(config) as session:
        await session.initialize()
        return await session.request(method, params)


class _StdioMcpSession:
    def __init__(self, config: McpServerConfig) -> None:
        self.config = config
        self.process: asyncio.subprocess.Process | None = None
        self._next_id = 1

    async def __aenter__(self) -> _StdioMcpSession:
        env = None if self.config.inherit_env else _minimal_child_env(self.config.env)
        if self.config.inherit_env:
            env = {**os.environ, **self.config.env}
        # stdio transport 禁止 shell=True；命令与参数分离，避免 MCP 名称或参数变成 shell 片段。
        self.process = await asyncio.create_subprocess_exec(
            self.config.command or "",
            *self.config.args,
            cwd=self.config.cwd,
            env=env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        return self

    async def __aexit__(self, *_: object) -> None:
        if self.process is None or self.process.returncode is not None:
            return
        self.process.terminate()
        try:
            await asyncio.wait_for(self.process.wait(), 2)
        except TimeoutError:
            self.process.kill()
            await self.process.wait()

    async def initialize(self) -> None:
        await self.request(
            "initialize",
            {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "tagent", "version": "0.1.0"},
            },
        )
        await self.notify("notifications/initialized", {})

    async def request(self, method: str, params: Mapping[str, Any]) -> dict[str, Any]:
        request_id = self._next_id
        self._next_id += 1
        await self._write({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        while True:
            message = await self._read()
            if message.get("id") != request_id:
                continue
            if "error" in message:
                raise McpClientError("MCP_PROTOCOL_ERROR", _jsonrpc_error_message(message["error"]))
            result = message.get("result") or {}
            if not isinstance(result, dict):
                raise McpClientError("MCP_PROTOCOL_ERROR", "MCP result 必须是对象")
            return result

    async def notify(self, method: str, params: Mapping[str, Any]) -> None:
        await self._write({"jsonrpc": "2.0", "method": method, "params": params})

    async def _write(self, message: Mapping[str, Any]) -> None:
        if self.process is None or self.process.stdin is None:
            raise McpClientError("MCP_CONNECTION_FAILED", "MCP stdio 未启动")
        data = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"
        self.process.stdin.write(data)
        await asyncio.wait_for(self.process.stdin.drain(), self.config.timeout_seconds)

    async def _read(self) -> dict[str, Any]:
        if self.process is None or self.process.stdout is None:
            raise McpClientError("MCP_CONNECTION_FAILED", "MCP stdio 未启动")
        line = await asyncio.wait_for(self.process.stdout.readline(), self.config.timeout_seconds)
        if not line:
            raise McpClientError("MCP_CONNECTION_FAILED", "MCP stdio 连接已关闭")
        try:
            message = json.loads(line)
        except json.JSONDecodeError as exc:
            raise McpClientError("MCP_PROTOCOL_ERROR", "MCP stdio 返回非 JSON") from exc
        if not isinstance(message, dict):
            raise McpClientError("MCP_PROTOCOL_ERROR", "MCP stdio 返回结构不合法")
        return message


class _StreamableHttpMcpSession:
    def __init__(self, config: McpServerConfig) -> None:
        self.config = config
        self._next_id = 1
        self._session_id: str | None = None
        self._client: httpx.AsyncClient | None = None

    async def __aenter__(self) -> _StreamableHttpMcpSession:
        self._client = httpx.AsyncClient(timeout=self.config.timeout_seconds)
        return self

    async def __aexit__(self, *_: object) -> None:
        if self._client is not None:
            await self._client.aclose()

    async def initialize(self) -> None:
        await self.request(
            "initialize",
            {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "tagent", "version": "0.1.0"},
            },
        )
        await self.notify("notifications/initialized", {})

    async def request(self, method: str, params: Mapping[str, Any]) -> dict[str, Any]:
        request_id = self._next_id
        self._next_id += 1
        response = await self._post(
            {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
        )
        if "error" in response:
            raise McpClientError("MCP_PROTOCOL_ERROR", _jsonrpc_error_message(response["error"]))
        result = response.get("result") or {}
        if not isinstance(result, dict):
            raise McpClientError("MCP_PROTOCOL_ERROR", "MCP result 必须是对象")
        return result

    async def notify(self, method: str, params: Mapping[str, Any]) -> None:
        await self._post({"jsonrpc": "2.0", "method": method, "params": params}, expect_body=False)

    async def _post(
        self, payload: Mapping[str, Any], *, expect_body: bool = True
    ) -> dict[str, Any]:
        if self._client is None or self.config.url is None:
            raise McpClientError("MCP_CONNECTION_FAILED", "MCP HTTP 未初始化")
        headers = {
            **self.config.headers,
            "accept": "application/json, text/event-stream",
            "content-type": "application/json",
            "mcp-protocol-version": MCP_PROTOCOL_VERSION,
        }
        if self._session_id:
            headers["mcp-session-id"] = self._session_id
        try:
            response = await self._client.post(self.config.url, headers=headers, json=payload)
        except httpx.TimeoutException as exc:
            raise McpClientError("MCP_TIMEOUT", "MCP HTTP 请求超时") from exc
        except httpx.HTTPError as exc:
            raise McpClientError("MCP_CONNECTION_FAILED", "MCP HTTP 连接失败") from exc
        if response.status_code >= 400:
            raise McpClientError("MCP_HTTP_ERROR", f"MCP HTTP 返回 {response.status_code}")
        session_id = response.headers.get("mcp-session-id")
        if session_id:
            self._session_id = session_id
        if not expect_body or response.status_code in {202, 204} or not response.content:
            return {}
        return _decode_http_message(response)


def _minimal_child_env(extra: Mapping[str, str]) -> dict[str, str]:
    env = {
        key: value
        for key, value in os.environ.items()
        if key in {"PATH", "HOME", "LANG", "LC_ALL", "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE"}
    }
    env.update(extra)
    return env


def _decode_http_message(response: httpx.Response) -> dict[str, Any]:
    content_type = response.headers.get("content-type", "")
    if "text/event-stream" in content_type:
        return _decode_sse_json(response.text)
    try:
        value = response.json()
    except json.JSONDecodeError as exc:
        raise McpClientError("MCP_PROTOCOL_ERROR", "MCP HTTP 返回非 JSON") from exc
    if not isinstance(value, dict):
        raise McpClientError("MCP_PROTOCOL_ERROR", "MCP HTTP 返回结构不合法")
    return value


def _decode_sse_json(text: str) -> dict[str, Any]:
    data_lines: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            if data_lines:
                break
            continue
        if line.startswith("data:"):
            data_lines.append(line[5:].strip())
    if not data_lines:
        raise McpClientError("MCP_PROTOCOL_ERROR", "MCP SSE 响应缺少 data")
    try:
        value = json.loads("\n".join(data_lines))
    except json.JSONDecodeError as exc:
        raise McpClientError("MCP_PROTOCOL_ERROR", "MCP SSE data 不是 JSON") from exc
    if not isinstance(value, dict):
        raise McpClientError("MCP_PROTOCOL_ERROR", "MCP SSE data 结构不合法")
    return value


def _jsonrpc_error_message(value: Any) -> str:
    if isinstance(value, dict):
        message = value.get("message")
        if isinstance(message, str) and message:
            return message[:200]
    return "MCP JSON-RPC 调用失败"


def _extract_mcp_content(result: Any) -> str:
    if not isinstance(result, dict):
        return json.dumps(result, ensure_ascii=False)
    content = result.get("content")
    if not isinstance(content, list):
        return json.dumps(result, ensure_ascii=False)
    parts: list[str] = []
    for item in content:
        if (
            isinstance(item, dict)
            and item.get("type") == "text"
            and isinstance(item.get("text"), str)
        ):
            parts.append(item["text"])
        elif isinstance(item, dict):
            parts.append(json.dumps(item, ensure_ascii=False, sort_keys=True))
        else:
            parts.append(str(item))
    return "\n".join(parts)
