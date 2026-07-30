from conftest import auth_header
from httpx import AsyncClient


async def test_用户可新增编辑删除自己的长期记忆(client: AsyncClient) -> None:
    created = await client.post(
        "/api/v1/memories",
        json={"content": "我喜欢先看结论", "memory_type": "preference"},
        headers=auth_header(),
    )
    assert created.status_code == 201
    memory_id = created.json()["id"]

    listed = await client.get("/api/v1/memories", headers=auth_header())
    assert listed.status_code == 200
    assert listed.json()[0]["content"] == "我喜欢先看结论"

    updated = await client.patch(
        f"/api/v1/memories/{memory_id}",
        json={"content": "我喜欢先给结论再解释"},
        headers=auth_header(),
    )
    assert updated.status_code == 200
    assert updated.json()["content"] == "我喜欢先给结论再解释"

    deleted = await client.delete(f"/api/v1/memories/{memory_id}", headers=auth_header())
    assert deleted.status_code == 204
    listed_again = await client.get("/api/v1/memories", headers=auth_header())
    assert listed_again.json() == []


async def test_长期记忆写入前会做dlp阻断(client: AsyncClient) -> None:
    blocked = await client.post(
        "/api/v1/memories",
        json={"content": "Bearer abcdefghijklmnopqrstuvwxyz123456"},
        headers=auth_header(),
    )

    assert blocked.status_code == 400
    assert blocked.json()["detail"]["code"] == "MEMORY_DLP_BLOCKED"
