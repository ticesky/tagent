from conftest import auth_header
from httpx import AsyncClient


async def test_mcp凭据加密托管且api不返回明文(client: AsyncClient) -> None:
    created = await client.post(
        "/api/v1/admin/mcp/servers",
        json={
            "name": "docs",
            "transport": "streamable_http",
            "url": "https://mcp.example.com/mcp",
            "credential_headers": {"Authorization": "Bearer secret-token"},
            "risk_level": "low",
            "status": "active",
        },
        headers=auth_header("admin-1", "admin"),
    )
    assert created.status_code == 201
    body = created.json()
    assert body["credential_header_names"] == ["Authorization"]
    assert "secret-token" not in str(body)

    listed = await client.get(
        "/api/v1/admin/mcp/servers",
        headers=auth_header("admin-1", "admin"),
    )
    assert "secret-token" not in str(listed.json())


async def test_mcp_ssrf默认阻断本地地址(client: AsyncClient) -> None:
    blocked = await client.post(
        "/api/v1/admin/mcp/servers",
        json={
            "name": "local",
            "transport": "streamable_http",
            "url": "http://127.0.0.1:8000/mcp",
            "risk_level": "low",
            "status": "active",
        },
        headers=auth_header("admin-1", "admin"),
    )

    assert blocked.status_code == 400
    assert blocked.json()["detail"]["code"] in {
        "MCP_HTTP_FORBIDDEN",
        "MCP_PRIVATE_HOST_BLOCKED",
    }
