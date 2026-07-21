import asyncio
import hashlib
import json
import socket
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from celery import Celery
from redis.asyncio import Redis
from sqlalchemy import select
from uuid6 import uuid7

from tagent_agent_api.events import append_event, publish_realtime_event
from tagent_agent_api.models import Message, Run, RuntimeCheckpoint, Thread, now_utc

from .config import get_worker_settings
from .database import session_factory
from .graph import build_runtime_graph
from .providers import build_provider

settings = get_worker_settings()
celery_app = Celery("tagent", broker=settings.celery_broker_url)
celery_app.conf.update(
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_serializer="json",
    accept_content=["json"],
    broker_connection_retry_on_startup=True,
)


async def save_checkpoint(session: Any, run_id: str, stage: str, state: dict[str, Any]) -> None:
    encoded = json.dumps(state, sort_keys=True, ensure_ascii=False).encode()
    session.add(
        RuntimeCheckpoint(
            id=str(uuid7()),
            run_id=run_id,
            stage=stage,
            state=state,
            checksum=hashlib.sha256(encoded).hexdigest(),
        )
    )


async def execute_run(run_id: str) -> None:
    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    last_generated = ""
    try:
        async with session_factory() as session:
            # FOR UPDATE 让重复投递只有一个Worker能把queued推进到running。
            run = await session.scalar(select(Run).where(Run.id == run_id).with_for_update())
            if run is None or run.status not in {"queued", "running", "cancelling"}:
                return
            lease_expires_at = run.lease_expires_at
            if lease_expires_at and lease_expires_at.tzinfo is None:
                lease_expires_at = lease_expires_at.replace(tzinfo=UTC)
            if (
                run.status == "running"
                and lease_expires_at is not None
                and lease_expires_at > datetime.now(UTC)
            ):
                # 重复投递不能与持有有效租约的 Worker 并行生成；租约过期才允许覆盖恢复。
                return
            lease_now = datetime.now(UTC)
            input_message = await session.get(Message, run.input_message_id)
            output_message = await session.get(Message, run.output_message_id)
            if input_message is None or output_message is None:
                raise RuntimeError("RUN_MESSAGE_MISSING")
            # 恢复时覆盖未完成草稿，明确牺牲Token级续写来避免两次生成内容拼接。
            if run.cancel_requested or run.status == "cancelling":
                await session.rollback()
                await finalize_cancelled(run_id, output_message.content, redis)
                return
            output_message.content = ""
            output_message.status = "streaming"
            run.status = "running"
            run.started_at = run.started_at or now_utc()
            run.lease_owner = f"{socket.gethostname()}:{run_id}"
            run.lease_expires_at = lease_now + timedelta(seconds=settings.run_lease_seconds)
            await save_checkpoint(
                session, run_id, "before_model", {"input_message_id": input_message.id}
            )
            await append_event(session, run, "run.started", {"status": "running"})
            await session.commit()

        graph = build_runtime_graph()
        state = await graph.ainvoke(
            {
                "messages": [{"role": "user", "content": input_message.content}],
                "dlp_rule": None,
                "dlp_hash": None,
            }
        )
        if state["dlp_rule"]:
            async with session_factory() as session:
                await save_checkpoint(
                    session,
                    run_id,
                    "egress_blocked",
                    {"rule_id": state["dlp_rule"], "content_hash": state["dlp_hash"]},
                )
                await session.commit()
            raise RuntimeError(f"DLP_BLOCKED:{state['dlp_rule']}:{state['dlp_hash']}")
        provider = build_provider(settings)
        content = ""
        buffer = ""
        last_flush = asyncio.get_running_loop().time()
        last_draft_flush = last_flush
        bytes_since_draft = 0
        async for delta in provider.stream(state["messages"]):
            if await cancel_requested(run_id, redis):
                await finalize_cancelled(run_id, content + buffer, redis)
                return
            buffer += delta
            last_generated = content + buffer
            bytes_since_draft += len(delta.encode("utf-8"))
            now = asyncio.get_running_loop().time()
            if (
                len(buffer) >= settings.delta_flush_chars
                or now - last_flush >= settings.delta_flush_seconds
            ):
                content += buffer
                persist_draft = (
                    bytes_since_draft >= settings.draft_flush_bytes
                    or now - last_draft_flush >= settings.draft_flush_seconds
                )
                await flush_delta(run_id, content, buffer, redis, persist_draft=persist_draft)
                if persist_draft:
                    last_draft_flush = now
                    bytes_since_draft = 0
                buffer = ""
                last_flush = now
        if buffer:
            content += buffer
            last_generated = content
            await flush_delta(run_id, content, buffer, redis, persist_draft=True)
        await finalize_success(run_id, content, redis)
    except Exception as exc:
        # 取消与模型异常可能竞态；终态写入前再检查权威取消标记，确保取消后不发失败/完成。
        if isinstance(exc, ConnectionError) and str(exc) == "RUN_LEASE_BUSY":
            # 重复投递撞到有效租约时任务已经由其他 Worker 执行，直接确认即可；
            # Celery 重试会制造无意义噪声，租约过期由 Dispatcher/故障恢复路径接管。
            return
        if await cancel_requested(run_id, redis):
            async with session_factory() as session:
                current = await session.get(Run, run_id)
                draft = await session.get(Message, current.output_message_id) if current else None
            await finalize_cancelled(
                run_id, last_generated or (draft.content if draft else ""), redis
            )
        elif isinstance(exc, ConnectionError | TimeoutError | httpx.TimeoutException):  # noqa: UP038
            # 瞬时中断保留 running 与租约，让 Celery 重试或租约接管重新生成；下次领取
            # 会覆盖旧草稿，不承诺从具体 Token 续写。
            async with session_factory() as lease_session:
                leased_run = await lease_session.get(Run, run_id, with_for_update=True)
                if leased_run and leased_run.status == "running":
                    # 当前 Worker 已停止写入，立即释放租约让 Celery 重试接管；若进程被
                    # 强杀无法执行此处，原租约到期仍提供最终恢复保障。
                    leased_run.lease_expires_at = now_utc()
                    await lease_session.commit()
            raise
        else:
            await finalize_failure(run_id, exc, redis)
    finally:
        await redis.aclose()


async def cancel_requested(run_id: str, redis: Redis) -> bool:
    """Redis 提供低延迟信号，数据库是 Redis 故障时的权威兜底。"""
    try:
        if await redis.exists(f"run:{run_id}:cancel"):
            return True
    except Exception:  # noqa: S110
        pass
    async with session_factory() as session:
        run = await session.get(Run, run_id)
        return bool(run and run.cancel_requested)


async def flush_delta(
    run_id: str,
    full_content: str,
    delta: str,
    redis: Redis,
    *,
    persist_draft: bool,
) -> None:
    async with session_factory() as session:
        run = await session.get(Run, run_id, with_for_update=True)
        if run is None or run.status != "running":
            return
        message = await session.get(Message, run.output_message_id)
        if message is None:
            raise RuntimeError("OUTPUT_MESSAGE_MISSING")
        # 草稿按 1 秒或 2KB 覆盖保存；恢复重试会先清空旧草稿，绝不拼接两次生成。
        if persist_draft:
            message.content = full_content
            message.updated_at = now_utc()
        event = await append_event(
            session,
            run,
            "message.delta",
            {"message_id": message.id, "delta": delta},
            persist=False,
        )
        run.lease_expires_at = datetime.now(UTC) + timedelta(seconds=settings.run_lease_seconds)
        await session.commit()
    await publish_realtime_event(redis, event)


async def finalize_success(run_id: str, content: str, redis: Redis) -> None:
    async with session_factory() as session:
        run = await session.get(Run, run_id, with_for_update=True)
        if run is None or run.status in {"cancelled", "failed", "succeeded"}:
            return
        message = await session.get(Message, run.output_message_id)
        thread = await session.get(Thread, run.thread_id, with_for_update=True)
        if message is None or thread is None:
            raise RuntimeError("RUN_RESOURCE_MISSING")
        if run.cancel_requested:
            await session.rollback()
            await finalize_cancelled(run_id, content, redis)
            return
        message.content, message.status = content, "completed"
        run.status, run.finished_at, run.lease_expires_at = "succeeded", now_utc(), None
        thread.active_run_id, thread.updated_at = None, now_utc()
        await save_checkpoint(session, run_id, "after_model", {"output_message_id": message.id})
        await append_event(
            session, run, "message.completed", {"message_id": message.id, "content": content}
        )
        await append_event(session, run, "run.completed", {"status": "succeeded"})
        await session.commit()


async def finalize_cancelled(run_id: str, content: str, redis: Redis) -> None:
    async with session_factory() as session:
        run = await session.get(Run, run_id, with_for_update=True)
        if run is None or run.status in {"succeeded", "failed", "cancelled"}:
            return
        message = await session.get(Message, run.output_message_id)
        thread = await session.get(Thread, run.thread_id, with_for_update=True)
        if message and thread:
            message.content, message.status = content, "cancelled"
            run.status, run.finished_at, run.lease_expires_at = "cancelled", now_utc(), None
            thread.active_run_id, thread.updated_at = None, now_utc()
            await append_event(
                session,
                run,
                "message.snapshot",
                {"message_id": message.id, "content": content, "status": "cancelled"},
            )
            await append_event(session, run, "run.cancelled", {"status": "cancelled"})
            await session.commit()


async def finalize_failure(run_id: str, exc: Exception, redis: Redis) -> None:
    raw_code = str(exc).split(":", 1)[0][:100]
    if raw_code not in {
        "DLP_BLOCKED",
        "MOCK_MODEL_FAILURE",
        "MODEL_CREDENTIAL_MISSING",
        "MODEL_PROVIDER_UNAVAILABLE",
    }:
        if isinstance(exc, httpx.TimeoutException):
            raw_code = "MODEL_TIMEOUT"
        elif isinstance(exc, httpx.HTTPStatusError):
            raw_code = "MODEL_HTTP_ERROR"
        else:
            raw_code = "RUN_FAILED"
    # DLP 审计只保存规则编号和提示词哈希，绝不记录命中的敏感原文。
    dlp_parts = str(exc).split(":", 2)
    dlp_rule = dlp_parts[1] if raw_code == "DLP_BLOCKED" and len(dlp_parts) > 1 else None
    dlp_hash = dlp_parts[2] if raw_code == "DLP_BLOCKED" and len(dlp_parts) > 2 else None
    code = raw_code
    async with session_factory() as session:
        run = await session.get(Run, run_id, with_for_update=True)
        if run is None or run.status in {"succeeded", "failed", "cancelled"}:
            return
        message = await session.get(Message, run.output_message_id)
        thread = await session.get(Thread, run.thread_id, with_for_update=True)
        if message and thread:
            message.status = "failed"
            run.status, run.error_code = "failed", code
            run.error_message = f"出站内容被规则 {dlp_rule} 阻断" if dlp_rule else "Agent运行失败"
            run.finished_at, run.lease_expires_at = now_utc(), None
            thread.active_run_id, thread.updated_at = None, now_utc()
            await append_event(
                session,
                run,
                "run.failed",
                {
                    "status": "failed",
                    "error_code": code,
                    **({"rule_id": dlp_rule} if dlp_rule else {}),
                    **({"content_hash": dlp_hash} if dlp_hash else {}),
                },
            )
            await session.commit()


@celery_app.task(  # type: ignore[misc, unused-ignore]
    name="tagent.execute_run",
    autoretry_for=(ConnectionError, TimeoutError),
    retry_backoff=True,
    retry_backoff_max=30,
    retry_jitter=True,
    max_retries=5,
)
def execute_run_task(run_id: str) -> None:
    asyncio.run(execute_run(run_id))
