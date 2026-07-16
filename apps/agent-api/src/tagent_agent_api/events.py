import json
from typing import Any

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession
from uuid6 import uuid7

from .config import get_settings
from .models import Run, RunEvent, now_utc


def stream_key(run_id: str) -> str:
    return f"run:{run_id}:events"


async def append_event(
    session: AsyncSession,
    run: Run,
    event_type: str,
    payload: dict[str, Any],
    *,
    persist: bool = True,
) -> RunEvent:
    """分配单调序号并构造事件。

    生命周期默认落 MySQL；高频 Delta 传入 ``persist=False``，只进入有限保留的
    由调用者在事务提交后发布 Redis Stream，同时回复完整草稿覆盖写 MySQL。这样
    断线窗口内可以细粒度重放，
    Stream 丢失或游标过期时又能用数据库快照恢复，不会让 Delta 无限膨胀业务表。
    """
    run.last_seq += 1
    event_id = str(uuid7())
    event = RunEvent(
        id=event_id,
        run_id=run.id,
        thread_id=run.thread_id,
        seq=run.last_seq,
        event_type=event_type,
        payload=payload,
        occurred_at=now_utc(),
    )
    if persist:
        session.add(event)
    await session.flush()
    return event


async def publish_realtime_event(redis: Redis, event: RunEvent) -> None:
    """只在包含草稿和序号的 MySQL 事务提交后发布 Delta。

    这个顺序避免数据库回滚而 Redis 已可见的幽灵事件；发布失败时不反向回滚业务
    事实，SSE 会从 MySQL 权威草稿生成 Snapshot 恢复。
    """
    envelope = {
        "id": event.id,
        "seq": event.seq,
        "schema_version": "1.0",
        "type": event.event_type,
        "run_id": event.run_id,
        "thread_id": event.thread_id,
        "occurred_at": event.occurred_at.isoformat(),
        "payload": event.payload,
    }
    try:
        await redis.xadd(
            stream_key(event.run_id),
            {"envelope": json.dumps(envelope, ensure_ascii=False)},
            maxlen=10_000,
            approximate=True,
        )
        await redis.expire(stream_key(event.run_id), get_settings().run_event_retention_seconds)
    except Exception:  # noqa: S110
        pass


async def read_stream_events(redis: Redis, run_id: str) -> list[dict[str, Any]]:
    """读取当前保留窗口；SSE 层按业务 ``seq`` 与 MySQL 事件归并。"""
    rows = await redis.xrange(stream_key(run_id), min="-", max="+", count=10_000)
    result: list[dict[str, Any]] = []
    for _, fields in rows:
        try:
            value = json.loads(fields["envelope"])
            if isinstance(value, dict):
                result.append(value)
        except (KeyError, TypeError, json.JSONDecodeError):
            # 单条损坏的实时事件不能击穿整条恢复链路；稍后会由快照校正。
            continue
    return result
