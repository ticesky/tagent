import asyncio
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from uuid6 import uuid7

from tagent_agent_api.database import create_schema, session_factory
from tagent_agent_api.models import OutboxEvent, Run

from .config import get_worker_settings
from .tasks import execute_run_task

settings = get_worker_settings()


async def dispatch_once() -> int:
    dispatched = 0
    async with session_factory() as session:
        # SKIP LOCKED允许以后横向扩展Dispatcher，而不会重复占用同一Outbox记录。
        rows = list(
            await session.scalars(
                select(OutboxEvent)
                .where(
                    OutboxEvent.status == "pending",
                    OutboxEvent.next_attempt_at <= datetime.now(UTC),
                )
                .order_by(OutboxEvent.created_at)
                .limit(settings.outbox_batch_size)
                .with_for_update(skip_locked=True)
            )
        )
        for event in rows:
            # 在发布前提交“投递中”租约，避免持有数据库锁进行网络操作。崩溃时超时记录会
            # 被下一轮回收；Celery task_id 与 Worker 状态锁共同保证重复投递安全。
            event.status = "dispatching"
            event.locked_at = datetime.now(UTC)
        await session.commit()

    for event in rows:
        published = False
        try:
            execute_run_task.apply_async(args=[event.aggregate_id], task_id=event.id)
            published = True
        except Exception:
            published = False
        async with session_factory() as session:
            current = await session.get(OutboxEvent, event.id, with_for_update=True)
            if current is None or current.status != "dispatching":
                continue
            try:
                if not published:
                    raise RuntimeError("CELERY_PUBLISH_FAILED")
                current.status = "dispatched"
                current.dispatched_at = datetime.now(UTC)
                current.locked_at = None
                dispatched += 1
            except Exception:
                current.attempts += 1
                current.status = "pending"
                current.locked_at = None
                delay = min(settings.outbox_max_backoff_seconds, 2 ** min(current.attempts, 6))
                current.next_attempt_at = datetime.now(UTC) + timedelta(seconds=delay)
            await session.commit()
    return dispatched


async def recover_stale_dispatches() -> int:
    """回收发布期间崩溃留下的租约；重复发布由 Worker 的 Run 行锁吸收。"""
    cutoff = datetime.now(UTC) - timedelta(seconds=30)
    recovered = 0
    async with session_factory() as session:
        rows = list(
            await session.scalars(
                select(OutboxEvent).where(
                    OutboxEvent.status == "dispatching", OutboxEvent.locked_at < cutoff
                )
            )
        )
        for event in rows:
            event.status = "pending"
            event.locked_at = None
            recovered += 1
        await session.commit()
    return recovered


async def recover_expired_runs() -> int:
    """把租约过期且仍为 running 的 Run 重新写入 Outbox。

    Celery 在 Worker 被强杀时通常会重投未确认任务；本扫描是 Broker 丢失任务时的
    最终兜底。恢复事件使用确定性 aggregate 检查，避免每轮制造重复任务。
    """
    recovered = 0
    now = datetime.now(UTC)
    async with session_factory() as session:
        runs = list(
            await session.scalars(
                select(Run)
                .where(Run.status == "running", Run.lease_expires_at <= now)
                .limit(settings.outbox_batch_size)
                .with_for_update(skip_locked=True)
            )
        )
        for run in runs:
            existing = await session.scalar(
                select(OutboxEvent.id).where(
                    OutboxEvent.aggregate_id == run.id,
                    OutboxEvent.status.in_(["pending", "dispatching"]),
                )
            )
            if existing:
                continue
            session.add(
                OutboxEvent(
                    id=str(uuid7()),
                    aggregate_id=run.id,
                    event_type="run.recover",
                    payload={"run_id": run.id, "reason": "lease_expired"},
                )
            )
            run.lease_owner = None
            recovered += 1
        await session.commit()
    return recovered


async def main() -> None:
    await create_schema()
    while True:
        await recover_stale_dispatches()
        await recover_expired_runs()
        count = await dispatch_once()
        await asyncio.sleep(0.2 if count else settings.outbox_poll_ms / 1000)


if __name__ == "__main__":
    asyncio.run(main())
