from conftest import auth_header
from httpx import AsyncClient


async def create_thread(client: AsyncClient, user_id: str = "user-1") -> str:
    response = await client.post(
        "/api/v1/threads", json={"title": "测试会话"}, headers=auth_header(user_id)
    )
    assert response.status_code == 201
    return str(response.json()["id"])


async def test_相同幂等键只创建一个运行(client: AsyncClient) -> None:
    thread_id = await create_thread(client)
    headers = {**auth_header(), "Idempotency-Key": "same-key"}
    body = {"client_message_id": "client-message-1", "content": "你好"}

    first = await client.post(f"/api/v1/threads/{thread_id}/runs", json=body, headers=headers)
    second = await client.post(f"/api/v1/threads/{thread_id}/runs", json=body, headers=headers)

    assert first.status_code == second.status_code == 202
    assert first.json()["id"] == second.json()["id"]
    messages = await client.get(f"/api/v1/threads/{thread_id}/messages", headers=auth_header())
    assert len(messages.json()) == 2


async def test_同会话活动运行返回稳定冲突码(client: AsyncClient) -> None:
    thread_id = await create_thread(client)
    first = await client.post(
        f"/api/v1/threads/{thread_id}/runs",
        json={"client_message_id": "message-1", "content": "第一条"},
        headers={**auth_header(), "Idempotency-Key": "key-1"},
    )
    second = await client.post(
        f"/api/v1/threads/{thread_id}/runs",
        json={"client_message_id": "message-2", "content": "第二条"},
        headers={**auth_header(), "Idempotency-Key": "key-2"},
    )

    assert first.status_code == 202
    assert second.status_code == 409
    assert second.json()["detail"]["code"] == "RUN_ACTIVE"


async def test_相同幂等键不同请求被拒绝(client: AsyncClient) -> None:
    thread_id = await create_thread(client)
    headers = {**auth_header(), "Idempotency-Key": "reused-key"}
    await client.post(
        f"/api/v1/threads/{thread_id}/runs",
        json={"client_message_id": "message-1", "content": "原请求"},
        headers=headers,
    )
    conflicting = await client.post(
        f"/api/v1/threads/{thread_id}/runs",
        json={"client_message_id": "message-2", "content": "不同请求"},
        headers=headers,
    )

    assert conflicting.status_code == 409
    assert conflicting.json()["detail"]["code"] == "IDEMPOTENCY_CONFLICT"


async def test_其他用户看不到会话和运行(client: AsyncClient) -> None:
    thread_id = await create_thread(client, "owner")
    created = await client.post(
        f"/api/v1/threads/{thread_id}/runs",
        json={"client_message_id": "message-1", "content": "秘密"},
        headers={**auth_header("owner"), "Idempotency-Key": "owner-key"},
    )
    run_id = created.json()["id"]

    messages = await client.get(
        f"/api/v1/threads/{thread_id}/messages", headers=auth_header("attacker")
    )
    run = await client.get(f"/api/v1/runs/{run_id}", headers=auth_header("attacker"))
    events = await client.get(f"/api/v1/runs/{run_id}/events", headers=auth_header("attacker"))

    assert messages.status_code == run.status_code == events.status_code == 404


async def test_取消重复调用保持幂等(client: AsyncClient) -> None:
    thread_id = await create_thread(client)
    created = await client.post(
        f"/api/v1/threads/{thread_id}/runs",
        json={"client_message_id": "message-1", "content": "慢慢回答"},
        headers={**auth_header(), "Idempotency-Key": "cancel-key"},
    )
    run_id = created.json()["id"]

    first = await client.post(f"/api/v1/runs/{run_id}/cancel", headers=auth_header())
    second = await client.post(f"/api/v1/runs/{run_id}/cancel", headers=auth_header())

    assert first.status_code == second.status_code == 200
    assert first.json()["status"] == second.json()["status"] == "cancelling"
