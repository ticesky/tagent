import hashlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from redis.asyncio import Redis
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from uuid6 import uuid7

from .auth import Identity, require_identity
from .config import get_settings
from .database import create_schema, get_session, session_factory
from .events import append_event, read_stream_events
from .models import Message, OutboxEvent, Run, RunEvent, Thread, now_utc
from .schemas import (
    CreateRunRequest,
    CreateThreadRequest,
    MessageResponse,
    RunResponse,
    ThreadResponse,
)

settings = get_settings()
redis_client = Redis.from_url(settings.redis_url, decode_responses=True)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    await create_schema()
    yield
    await redis_client.aclose()


app = FastAPI(title="Tagent Agent API", version="0.1.0", lifespan=lifespan)


def thread_dto(item: Thread) -> ThreadResponse:
    return ThreadResponse.model_validate(item, from_attributes=True)


def message_dto(item: Message) -> MessageResponse:
    return MessageResponse.model_validate(item, from_attributes=True)


def run_dto(item: Run) -> RunResponse:
    return RunResponse.model_validate(item, from_attributes=True)


async def owned_thread(
    session: AsyncSession, thread_id: str, identity: Identity, *, lock: bool = False
) -> Thread:
    statement = select(Thread).where(
        Thread.id == thread_id, Thread.user_id == identity.user_id, Thread.org_id == identity.org_id
    )
    if lock:
        statement = statement.with_for_update()
    item = await session.scalar(statement)
    if item is None:
        # 所有权错误与不存在统一返回404，避免泄漏其他用户资源是否存在。
        raise HTTPException(status.HTTP_404_NOT_FOUND, "会话不存在")
    return item


async def owned_run(
    session: AsyncSession, run_id: str, identity: Identity, *, lock: bool = False
) -> Run:
    statement = select(Run).where(Run.id == run_id, Run.user_id == identity.user_id)
    if lock:
        statement = statement.with_for_update()
    item = await session.scalar(statement)
    if item is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "运行不存在")
    return item


@app.get("/health")
async def health() -> dict[str, str]:
    try:
        async with session_factory() as session:
            await session.execute(select(1))
        await redis_client.ping()
    except Exception as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "依赖服务尚未就绪") from exc
    return {"status": "ok"}


@app.post("/api/v1/threads", response_model=ThreadResponse, status_code=201)
async def create_thread(
    body: CreateThreadRequest,
    identity: Identity = Depends(require_identity),
    session: AsyncSession = Depends(get_session),
) -> ThreadResponse:
    item = Thread(
        id=str(uuid7()), org_id=identity.org_id, user_id=identity.user_id, title=body.title
    )
    session.add(item)
    await session.commit()
    return thread_dto(item)


@app.get("/api/v1/threads", response_model=list[ThreadResponse])
async def list_threads(
    identity: Identity = Depends(require_identity),
    session: AsyncSession = Depends(get_session),
) -> list[ThreadResponse]:
    rows = await session.scalars(
        select(Thread)
        .where(Thread.user_id == identity.user_id, Thread.org_id == identity.org_id)
        .order_by(Thread.updated_at.desc())
    )
    return [thread_dto(item) for item in rows]


@app.get("/api/v1/threads/{thread_id}/messages", response_model=list[MessageResponse])
async def list_messages(
    thread_id: str,
    identity: Identity = Depends(require_identity),
    session: AsyncSession = Depends(get_session),
) -> list[MessageResponse]:
    await owned_thread(session, thread_id, identity)
    rows = await session.scalars(
        select(Message).where(Message.thread_id == thread_id).order_by(Message.sequence)
    )
    return [message_dto(item) for item in rows]


@app.post("/api/v1/threads/{thread_id}/runs", response_model=RunResponse, status_code=202)
async def create_run(
    thread_id: str,
    body: CreateRunRequest,
    idempotency_key: str = Header(alias="Idempotency-Key", min_length=1, max_length=100),
    identity: Identity = Depends(require_identity),
    session: AsyncSession = Depends(get_session),
) -> RunResponse:
    request_hash = hashlib.sha256(
        f"{thread_id}\0{body.client_message_id}\0{body.content}".encode()
    ).hexdigest()
    try:
        # 显式事务与 Thread 行锁把所有权、幂等、活动 Run、两条消息和 Outbox
        # 作为一个不可分割操作；任何约束冲突都会整体回滚。
        async with session.begin():
            thread = await owned_thread(session, thread_id, identity, lock=True)
            existing = await session.scalar(
                select(Run).where(
                    Run.user_id == identity.user_id, Run.idempotency_key == idempotency_key
                )
            )
            if existing is not None:
                if existing.thread_id != thread_id or existing.request_hash != request_hash:
                    raise HTTPException(
                        status.HTTP_409_CONFLICT,
                        detail={"code": "IDEMPOTENCY_CONFLICT"},
                    )
                return run_dto(existing)
            if thread.active_run_id:
                active = await session.get(Run, thread.active_run_id)
                if active and active.status in {"queued", "running", "cancelling"}:
                    raise HTTPException(
                        status.HTTP_409_CONFLICT,
                        detail={"code": "RUN_ACTIVE", "run_id": thread.active_run_id},
                    )
                # 只清理由崩溃留下且已确认终态的陈旧指针。
                thread.active_run_id = None
            max_sequence = await session.scalar(
                select(func.coalesce(func.max(Message.sequence), 0)).where(
                    Message.thread_id == thread_id
                )
            )
            next_sequence = (max_sequence or 0) + 1
            run_id, user_message_id, assistant_message_id = (
                str(uuid7()),
                str(uuid7()),
                str(uuid7()),
            )
            user_message = Message(
                id=user_message_id,
                thread_id=thread_id,
                run_id=run_id,
                client_message_id=body.client_message_id,
                role="user",
                content=body.content,
                status="completed",
                sequence=next_sequence,
            )
            assistant_message = Message(
                id=assistant_message_id,
                thread_id=thread_id,
                run_id=run_id,
                role="assistant",
                content="",
                status="streaming",
                sequence=next_sequence + 1,
            )
            run = Run(
                id=run_id,
                thread_id=thread_id,
                user_id=identity.user_id,
                input_message_id=user_message_id,
                output_message_id=assistant_message_id,
                idempotency_key=idempotency_key,
                request_hash=request_hash,
            )
            thread.active_run_id = run_id
            thread.updated_at = now_utc()
            if thread.title == "新会话":
                thread.title = body.content.replace("\n", " ").strip()[:40] or "新会话"
            session.add_all([user_message, assistant_message, run])
            await session.flush()
            await append_event(session, run, "run.queued", {"status": "queued"})
            session.add(
                OutboxEvent(
                    id=str(uuid7()),
                    aggregate_id=run_id,
                    event_type="run.queued",
                    payload={"run_id": run_id},
                )
            )
    except IntegrityError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, "请求已存在或会话状态发生变化") from exc
    return run_dto(run)


@app.get("/api/v1/runs/{run_id}", response_model=RunResponse)
async def get_run(
    run_id: str,
    identity: Identity = Depends(require_identity),
    session: AsyncSession = Depends(get_session),
) -> RunResponse:
    return run_dto(await owned_run(session, run_id, identity))


@app.post("/api/v1/runs/{run_id}/cancel", response_model=RunResponse)
async def cancel_run(
    run_id: str,
    identity: Identity = Depends(require_identity),
    session: AsyncSession = Depends(get_session),
) -> RunResponse:
    async with session.begin():
        run = await owned_run(session, run_id, identity, lock=True)
        if run.status in {"succeeded", "failed", "cancelled"}:
            return run_dto(run)
        if not run.cancel_requested:
            run.cancel_requested = True
            run.status = "cancelling"
            await append_event(session, run, "run.cancelling", {"status": "cancelling"})
    try:
        await redis_client.set(f"run:{run.id}:cancel", "1", ex=3600)
    except Exception:  # noqa: S110
        # 数据库取消标志是权威来源，Redis 仅缩短 Worker 感知延迟。
        pass
    return run_dto(run)


def serialize_event(event: RunEvent) -> dict[str, Any]:
    return {
        "id": event.id,
        "seq": event.seq,
        "schema_version": "1.0",
        "type": event.event_type,
        "run_id": event.run_id,
        "thread_id": event.thread_id,
        "occurred_at": event.occurred_at.astimezone(UTC).isoformat(),
        "payload": event.payload,
    }


def snapshot_events(run: Run, message: Message | None) -> list[dict[str, Any]]:
    """构造权威恢复快照。

    快照复用当前 ``last_seq``，客户端将它视作覆盖边界而不是新的生命周期事实；
    因此恢复本身不会修改 Run，也不会因反复重连不断推进序号。
    """
    occurred_at = now_utc().isoformat()
    events: list[dict[str, Any]] = [
        {
            "id": f"snapshot:{run.id}:{run.last_seq}:run",
            "seq": run.last_seq,
            "schema_version": "1.0",
            "type": "run.snapshot",
            "run_id": run.id,
            "thread_id": run.thread_id,
            "occurred_at": occurred_at,
            "payload": {
                "status": run.status,
                "content": message.content if message else "",
                "last_seq": run.last_seq,
            },
        }
    ]
    if message is not None:
        events.append(
            {
                "id": f"snapshot:{run.id}:{run.last_seq}:message",
                "seq": run.last_seq,
                "schema_version": "1.0",
                "type": "message.snapshot",
                "run_id": run.id,
                "thread_id": run.thread_id,
                "occurred_at": occurred_at,
                "payload": {
                    "message_id": message.id,
                    "content": message.content,
                    "status": message.status,
                    "last_seq": run.last_seq,
                },
            }
        )
    return events


@app.get("/api/v1/runs/{run_id}/events")
async def stream_events(
    request: Request,
    run_id: str,
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    cursor: int | None = None,
    identity: Identity = Depends(require_identity),
    session: AsyncSession = Depends(get_session),
) -> StreamingResponse:
    await owned_run(session, run_id, identity)
    after_seq = cursor or 0
    cursor_valid = not last_event_id
    if last_event_id:
        previous = await session.scalar(
            select(RunEvent).where(RunEvent.id == last_event_id, RunEvent.run_id == run_id)
        )
        if previous:
            after_seq = max(after_seq, previous.seq)
            cursor_valid = True
        else:
            # Delta 的 ID 只存在 Redis；保留窗口内仍然可以精确定位。
            try:
                retained = await read_stream_events(redis_client, run_id)
            except Exception:
                retained = []
            matched = next((item for item in retained if item.get("id") == last_event_id), None)
            if matched is not None:
                after_seq = max(after_seq, int(matched["seq"]))
                cursor_valid = True

    async def generate() -> AsyncIterator[str]:
        import asyncio
        import json

        nonlocal after_seq
        if not cursor_valid:
            # 游标不在 MySQL 或 Redis 保留窗口，先覆盖客户端草稿再转入实时跟随。
            async with session_factory() as snapshot_session:
                snapshot_run = await snapshot_session.get(Run, run_id)
                snapshot_message = (
                    await snapshot_session.get(Message, snapshot_run.output_message_id)
                    if snapshot_run
                    else None
                )
            if snapshot_run:
                for envelope in snapshot_events(snapshot_run, snapshot_message):
                    data = json.dumps(envelope, ensure_ascii=False)
                    yield f"id: {envelope['id']}\nevent: {envelope['type']}\ndata: {data}\n\n"
                after_seq = snapshot_run.last_seq
        idle_ticks = 0
        while not await request.is_disconnected():
            async with session_factory() as event_session:
                stored_events = list(
                    await event_session.scalars(
                        select(RunEvent)
                        .where(RunEvent.run_id == run_id, RunEvent.seq > after_seq)
                        .order_by(RunEvent.seq)
                    )
                )
                current_run = await event_session.get(Run, run_id)
            try:
                realtime_events = [
                    item
                    for item in await read_stream_events(redis_client, run_id)
                    if int(item.get("seq", -1)) > after_seq
                ]
            except Exception:
                realtime_events = []
            merged = {event.seq: serialize_event(event) for event in stored_events}
            merged.update({int(item["seq"]): item for item in realtime_events})
            events = [merged[key] for key in sorted(merged)]
            expected_seq = after_seq + 1
            has_gap = False
            for event in events:
                if int(event["seq"]) != expected_seq:
                    has_gap = True
                    break
                expected_seq += 1
            if (
                current_run
                and current_run.last_seq > after_seq
                and (not events or has_gap)
            ):
                # Redis Stream 丢失会在 seq 上形成缺口，缺口也可能夹在工具事件和
                # message.delta 之间。此时不能静默等待或跳过缺失 Delta，否则刷新后
                # 的活动回复会卡在旧草稿；MySQL 完整草稿作为权威快照覆盖客户端。
                async with session_factory() as snapshot_session:
                    message = await snapshot_session.get(Message, current_run.output_message_id)
                for envelope in snapshot_events(current_run, message):
                    data = json.dumps(envelope, ensure_ascii=False)
                    yield (f"id: {envelope['id']}\nevent: {envelope['type']}\ndata: {data}\n\n")
                after_seq = current_run.last_seq
                continue
            if events:
                idle_ticks = 0
                for event in events:
                    after_seq = int(event["seq"])
                    data = json.dumps(event, ensure_ascii=False)
                    yield f"id: {event['id']}\nevent: {event['type']}\ndata: {data}\n\n"
            else:
                idle_ticks += 1
                if current_run and current_run.status in {"succeeded", "failed", "cancelled"}:
                    break
                ticks_per_heartbeat = max(
                    1, int(settings.sse_heartbeat_seconds / settings.sse_poll_seconds)
                )
                if idle_ticks % ticks_per_heartbeat == 0:
                    yield ": keepalive\n\n"
                await asyncio.sleep(settings.sse_poll_seconds)

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )
