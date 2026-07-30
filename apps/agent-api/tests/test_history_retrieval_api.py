from conftest import auth_header
from httpx import AsyncClient

from tagent_agent_api.database import session_factory
from tagent_agent_api.models import HistoryRetrievalEvent


async def test_历史召回调试接口只返回当前Run的元数据(client: AsyncClient) -> None:
    thread = await client.post("/api/v1/threads", json={"title": "测试会话"}, headers=auth_header())
    assert thread.status_code == 201
    thread_id = thread.json()["id"]
    run = await client.post(
        f"/api/v1/threads/{thread_id}/runs",
        json={"client_message_id": "message-1", "content": "你刚才说的 BASE_URL 是多少？"},
        headers={**auth_header(), "Idempotency-Key": "history-key"},
    )
    assert run.status_code == 202
    run_id = run.json()["id"]

    async with session_factory() as session:
        session.add(
            HistoryRetrievalEvent(
                id="history-event-1",
                org_id="default",
                user_id="user-1",
                thread_id=thread_id,
                run_id=run_id,
                query_hash="query-hash",
                query_preview="你刚才说的 BASE_URL 是多少？",
                trigger_reason="history_hint",
                candidate_count=1,
                injected_count=1,
                payload={
                    "hits": [
                        {
                            "message_id": "message-1",
                            "thread_id": thread_id,
                            "run_id": run_id,
                            "sequence": 1,
                            "role": "assistant",
                            "source_type": "config",
                            "score": 42,
                            "snippet": "BASE_URL=https://api.example.com",
                            "content_hash": "hash",
                            "filter_reasons": ["keyword:base_url"],
                            "selected": True,
                        }
                    ]
                },
            )
        )
        await session.commit()

    response = await client.get(
        f"/api/v1/runs/{run_id}/history-retrievals",
        headers=auth_header(),
    )

    assert response.status_code == 200
    body = response.json()
    assert len(body) == 1
    assert body[0]["query_preview"] == "你刚才说的 BASE_URL 是多少？"
    assert body[0]["hits"][0]["snippet"] == "BASE_URL=https://api.example.com"

    blocked = await client.get(
        f"/api/v1/runs/{run_id}/history-retrievals",
        headers=auth_header("attacker"),
    )
    assert blocked.status_code == 404
