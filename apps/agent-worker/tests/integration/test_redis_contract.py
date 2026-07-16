import pytest
from redis.asyncio import Redis

from tagent_agent_worker.config import get_worker_settings


@pytest.mark.integration
@pytest.mark.asyncio
async def test_真实redis支持stream() -> None:
    settings = get_worker_settings()
    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    key = "tagent:integration:events"
    try:
        entry_id = await redis.xadd(key, {"event": "ok"})
        rows = await redis.xrange(key, min=entry_id, max=entry_id)
        assert rows[0][1]["event"] == "ok"
    finally:
        await redis.delete(key)
        await redis.aclose()
