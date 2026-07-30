from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any


class McpProbeError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}:{message}")
        self.code = code
        self.message = message


def probe_streamable_http_tools(
    url: str,
    *,
    headers: dict[str, str],
    timeout_seconds: float,
) -> list[dict[str, Any]]:
    """管理端最小真实探测：initialize 后拉取 tools/list。

    这里不用 Worker 连接池，避免管理 API 持有长连接；探测结果只用于刷新工具缓存。
    凭据由调用方解密后以内存变量传入，异常消息不能包含 header 明文。
    """

    session_id: str | None = None
    initialize, session_id = _post_jsonrpc(
        url,
        headers=headers,
        session_id=session_id,
        body={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "tagent-admin", "version": "0.1.0"},
            },
        },
        timeout_seconds=timeout_seconds,
    )
    if "error" in initialize:
        raise McpProbeError("MCP_PROTOCOL_ERROR", "MCP initialize 返回错误")
    _post_jsonrpc(
        url,
        headers=headers,
        session_id=session_id,
        body={
            "jsonrpc": "2.0",
            "method": "notifications/initialized",
            "params": {},
        },
        timeout_seconds=timeout_seconds,
        expect_body=False,
    )
    listed, _ = _post_jsonrpc(
        url,
        headers=headers,
        session_id=session_id,
        body={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        timeout_seconds=timeout_seconds,
    )
    result = listed.get("result") if isinstance(listed, dict) else None
    tools = result.get("tools") if isinstance(result, dict) else None
    if not isinstance(tools, list):
        raise McpProbeError("MCP_PROTOCOL_ERROR", "MCP tools/list 返回结构不合法")
    return [tool for tool in tools if isinstance(tool, dict)]


def _post_jsonrpc(
    url: str,
    *,
    headers: dict[str, str],
    session_id: str | None,
    body: dict[str, Any],
    timeout_seconds: float,
    expect_body: bool = True,
) -> tuple[dict[str, Any], str | None]:
    request_headers = {
        **headers,
        "accept": "application/json, text/event-stream",
        "content-type": "application/json",
        "mcp-protocol-version": "2025-06-18",
    }
    if session_id:
        request_headers["mcp-session-id"] = session_id
    data = json.dumps(body, ensure_ascii=False).encode()
    # 调用方在进入探测前已执行 validate_mcp_http_url；这里仅对已校验 MCP URL 发 POST。
    request = urllib.request.Request(  # noqa: S310
        url, data=data, headers=request_headers, method="POST"
    )
    try:
        # URL 已由 MCP SSRF Guard 校验，避免 urllib 被用来访问 file:// 或内网地址。
        with urllib.request.urlopen(request, timeout=timeout_seconds) as response:  # noqa: S310
            next_session_id = response.headers.get("mcp-session-id") or session_id
            raw = response.read().decode()
            if not expect_body or response.status in {202, 204} or not raw:
                return {}, next_session_id
            return _decode_response(raw, response.headers.get("content-type", "")), next_session_id
    except urllib.error.HTTPError as exc:
        raise McpProbeError("MCP_HTTP_ERROR", f"MCP HTTP 返回 {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise McpProbeError("MCP_CONNECTION_FAILED", "MCP 连接失败") from exc
    except TimeoutError as exc:
        raise McpProbeError("MCP_TIMEOUT", "MCP 请求超时") from exc


def _decode_response(raw: str, content_type: str) -> dict[str, Any]:
    if "text/event-stream" in content_type:
        data_lines = [
            line[5:].strip() for line in raw.splitlines() if line.strip().startswith("data:")
        ]
        if not data_lines:
            raise McpProbeError("MCP_PROTOCOL_ERROR", "MCP SSE 缺少 data")
        raw = "\n".join(data_lines)
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise McpProbeError("MCP_PROTOCOL_ERROR", "MCP 返回非 JSON") from exc
    if not isinstance(value, dict):
        raise McpProbeError("MCP_PROTOCOL_ERROR", "MCP 返回结构不合法")
    return value
