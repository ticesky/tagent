import json
import sys

import httpx
import pytest

from tagent_agent_worker.mcp import (
    McpClientError,
    McpConnectionPool,
    _decode_sse_json,
    call_mcp_tool,
    list_mcp_tools,
    load_mcp_server_configs,
)


def test_mcp配置支持_stdio_和_streamable_http() -> None:
    raw = json.dumps(
        [
            {"name": "local", "transport": "stdio", "command": sys.executable},
            {"name": "remote", "transport": "streamable_http", "url": "http://127.0.0.1/mcp"},
        ]
    )

    configs = load_mcp_server_configs(raw)

    assert configs["local"].transport == "stdio"
    assert configs["remote"].transport == "streamable_http"


@pytest.mark.asyncio
async def test_stdio_mcp_可列出并调用工具() -> None:
    server_code = r"""
import json
import sys
for line in sys.stdin:
    message = json.loads(line)
    if "id" not in message:
        continue
    method = message.get("method")
    if method == "initialize":
        result = {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "serverInfo": {"name": "test"},
        }
    elif method == "tools/list":
        result = {
            "tools": [
                {"name": "add", "description": "加法", "inputSchema": {"type": "object"}}
            ]
        }
    elif method == "tools/call":
        args = message.get("params", {}).get("arguments", {})
        result = {
            "content": [
                {"type": "text", "text": str(args.get("a", 0) + args.get("b", 0))}
            ],
            "isError": False,
        }
    else:
        result = {}
    print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}), flush=True)
"""
    raw = json.dumps(
        [
            {
                "name": "math",
                "transport": "stdio",
                "command": sys.executable,
                "args": ["-c", server_code],
                "timeout_seconds": 3,
            }
        ]
    )

    tools = await list_mcp_tools(raw)
    result = await call_mcp_tool(raw, "math", "add", {"a": 1, "b": 2})

    assert tools[0].name == "add"
    assert result == "3"


def test_streamable_http_sse_响应可解析_jsonrpc() -> None:
    decoded = _decode_sse_json(
        'event: message\n'
        'data: {"jsonrpc":"2.0","id":1,"result":{"content":[{"type":"text","text":"ok"}]}}\n\n'
    )

    assert decoded["result"]["content"][0]["text"] == "ok"


@pytest.mark.asyncio
async def test_streamable_http_mcp_可处理会话头与sse响应(monkeypatch: pytest.MonkeyPatch) -> None:
    import tagent_agent_worker.mcp as mcp_module

    class _FakeClient:
        def __init__(self, **_: object) -> None:
            self.calls: list[dict[str, object]] = []

        async def post(
            self, url: str, headers: dict[str, str], json: dict[str, object]
        ) -> httpx.Response:
            self.calls.append({"url": url, "headers": headers, "json": json})
            method = json.get("method")
            if method == "initialize":
                return httpx.Response(
                    200,
                    headers={
                        "content-type": "application/json",
                        "mcp-session-id": "session-1",
                    },
                    json={"jsonrpc": "2.0", "id": json["id"], "result": {}},
                )
            if method == "notifications/initialized":
                return httpx.Response(202, headers={"content-type": "application/json"})
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                text=(
                    "event: message\n"
                    f'data: {{"jsonrpc":"2.0","id":{json["id"]},'
                    '"result":{"content":[{"type":"text","text":"pong"}]}}\n\n'
                ),
            )

        async def aclose(self) -> None:
            return None

    monkeypatch.setattr(mcp_module.httpx, "AsyncClient", _FakeClient)
    raw = json.dumps(
        [
            {
                "name": "remote",
                "transport": "streamable_http",
                "url": "http://127.0.0.1/mcp",
                "allow_http": True,
                "allow_private_hosts": True,
            }
        ]
    )

    result = await call_mcp_tool(raw, "remote", "ping", {})

    assert result == "pong"


@pytest.mark.asyncio
async def test_streamable_http_mcp_默认阻断内网地址() -> None:
    raw = json.dumps(
        [{"name": "remote", "transport": "streamable_http", "url": "http://127.0.0.1/mcp"}]
    )

    with pytest.raises(McpClientError) as error:
        await call_mcp_tool(raw, "remote", "ping", {})

    assert error.value.error_code == "MCP_HTTP_FORBIDDEN"


@pytest.mark.asyncio
async def test_mcp连接池会缓存_tools_list(monkeypatch: pytest.MonkeyPatch) -> None:
    import tagent_agent_worker.mcp as mcp_module

    calls = 0

    class _FakeClient:
        def __init__(self, **_: object) -> None:
            return None

        async def post(
            self, url: str, headers: dict[str, str], json: dict[str, object]
        ) -> httpx.Response:
            nonlocal calls
            method = json.get("method")
            if method == "initialize":
                return httpx.Response(200, json={"jsonrpc": "2.0", "id": json["id"], "result": {}})
            if method == "notifications/initialized":
                return httpx.Response(202)
            calls += 1
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": json["id"],
                    "result": {
                        "tools": [
                            {
                                "name": "ping",
                                "description": "测试",
                                "inputSchema": {"type": "object"},
                            }
                        ]
                    },
                },
            )

        async def aclose(self) -> None:
            return None

    monkeypatch.setattr(mcp_module.httpx, "AsyncClient", _FakeClient)
    raw = json.dumps(
        [
            {
                "name": "remote",
                "transport": "streamable_http",
                "url": "http://127.0.0.1/mcp",
                "allow_http": True,
                "allow_private_hosts": True,
                "tool_cache_ttl_seconds": 60,
            }
        ]
    )
    pool = McpConnectionPool()

    first = await pool.list_tools(raw)
    second = await pool.list_tools(raw)

    assert first[0].name == second[0].name == "ping"
    assert calls == 1
