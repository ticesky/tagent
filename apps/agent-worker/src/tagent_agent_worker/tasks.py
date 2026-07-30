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
from .dlp import inspect_egress
from .graph import build_runtime_graph
from .history import (
    HistoryRetrievalSettingsView,
    build_history_retrieval_context,
    insert_system_context,
    record_history_retrieval,
    refresh_history_search_index,
)
from .mcp import mcp_risk_levels
from .mcp_registry import build_runtime_mcp_servers_json
from .memory import (
    MemorySettingsView,
    build_memory_context_messages,
    extract_and_store_long_memories,
    refresh_thread_summary,
)
from .providers import build_provider
from .skills import build_skill_context, load_skills, select_matching_skills
from .tools import (
    ToolError,
    build_tool_result_context,
    detect_tool_call,
    preview_tool_arguments,
    run_tool,
)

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


def memory_settings() -> MemorySettingsView:
    return MemorySettingsView(
        memory_enabled=settings.memory_enabled,
        long_memory_enabled=settings.long_memory_enabled,
        memory_max_items=settings.memory_max_items,
        context_max_tokens=settings.context_max_tokens,
        context_recent_messages=settings.context_recent_messages,
        summary_trigger_tokens=settings.summary_trigger_tokens,
        summary_target_tokens=settings.summary_target_tokens,
    )


def history_settings() -> HistoryRetrievalSettingsView:
    return HistoryRetrievalSettingsView(
        history_retrieval_enabled=settings.history_retrieval_enabled,
        history_retrieval_scope=settings.history_retrieval_scope,
        history_retrieval_max_results=settings.history_retrieval_max_results,
        history_retrieval_max_snippet_chars=settings.history_retrieval_max_snippet_chars,
        history_retrieval_min_score=settings.history_retrieval_min_score,
        history_retrieval_cross_thread_enabled=settings.history_retrieval_cross_thread_enabled,
        context_recent_messages=settings.context_recent_messages,
        context_max_tokens=settings.context_max_tokens,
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


async def publish_event_after_commit(
    redis: Redis,
    run_id: str,
    event_type: str,
    payload: dict[str, Any],
    *,
    checkpoint_stage: str | None = None,
    checkpoint_state: dict[str, Any] | None = None,
) -> bool:
    async with session_factory() as session:
        run = await session.get(Run, run_id, with_for_update=True)
        if run is None or run.status not in {"running", "cancelling"}:
            return False
        if checkpoint_stage and checkpoint_state is not None:
            await save_checkpoint(session, run_id, checkpoint_stage, checkpoint_state)
        event = await append_event(session, run, event_type, payload)
        run.lease_expires_at = datetime.now(UTC) + timedelta(seconds=settings.run_lease_seconds)
        await session.commit()
    await publish_realtime_event(redis, event)
    return True


async def maybe_run_tool_loop(
    run_id: str,
    original_content: str,
    messages: list[dict[str, str]],
    redis: Redis,
    *,
    org_id: str,
) -> list[dict[str, str]] | None:
    """执行首轮最小工具循环。

    当前支持安全 calculator 与显式 MCP 指令。这里仍先走平台侧受控协议，而不是
    直接把模型原生 tool calling 放开，是为了让事件、审批、DLP、取消和恢复边界
    在更多外部副作用接入前保持可审计。
    """

    if not settings.tool_execution_enabled:
        return messages
    runtime_mcp_servers_json = "[]"
    if settings.mcp_enabled:
        if settings.mcp_database_enabled:
            async with session_factory() as session:
                runtime_mcp_servers_json = await build_runtime_mcp_servers_json(
                    session, org_id=org_id, settings=settings
                )
        else:
            runtime_mcp_servers_json = settings.mcp_servers_json
    risk_levels = mcp_risk_levels(runtime_mcp_servers_json) if settings.mcp_enabled else {}
    tool_call = detect_tool_call(run_id, original_content, risk_levels)
    if tool_call is None:
        return messages
    arguments_preview = preview_tool_arguments(tool_call.arguments)
    request_payload = {
        "tool_call_id": tool_call.tool_call_id,
        "name": tool_call.name,
        "status": "requested",
        "risk_level": tool_call.risk_level,
        "arguments_preview": arguments_preview,
    }
    recorded = await publish_event_after_commit(
        redis,
        run_id,
        "tool.requested",
        request_payload,
        checkpoint_stage="before_tool",
        checkpoint_state={
            "tool_call_id": tool_call.tool_call_id,
            "name": tool_call.name,
            "risk_level": tool_call.risk_level,
            "arguments_preview": arguments_preview,
        },
    )
    if not recorded:
        return None

    # 首轮没有人工审批接口；遇到非低风险工具，或者本地显式要求审批时，直接
    # 以审批阻断结束 Run，避免把未审核的副作用伪装成已执行成功。
    if tool_call.risk_level != "low" or settings.tool_require_approval:
        approval_payload = {
            "approval_id": f"approval_{tool_call.tool_call_id}",
            "tool_call_id": tool_call.tool_call_id,
            "name": tool_call.name,
            "status": "approval.required",
            "risk_level": tool_call.risk_level,
            "reason": "工具需要人工审批才能执行",
            "arguments_preview": arguments_preview,
        }
        if not await publish_event_after_commit(
            redis,
            run_id,
            "approval.required",
            approval_payload,
            checkpoint_stage="tool_blocked",
            checkpoint_state=approval_payload,
        ):
            return None
        failed_payload = {
            "tool_call_id": tool_call.tool_call_id,
            "name": tool_call.name,
            "status": "failed",
            "risk_level": tool_call.risk_level,
            "error_code": "TOOL_APPROVAL_REQUIRED",
            "message": "工具需要人工审批",
        }
        await publish_event_after_commit(
            redis,
            run_id,
            "tool.failed",
            failed_payload,
            checkpoint_stage="tool_blocked",
            checkpoint_state=failed_payload,
        )
        raise RuntimeError("TOOL_APPROVAL_REQUIRED")

    if await cancel_requested(run_id, redis):
        await finalize_cancelled(run_id, "", redis)
        return None

    started_payload = {
        "tool_call_id": tool_call.tool_call_id,
        "name": tool_call.name,
        "status": "started",
        "risk_level": tool_call.risk_level,
        "arguments_preview": arguments_preview,
    }
    if not await publish_event_after_commit(
        redis,
        run_id,
        "tool.started",
        started_payload,
        checkpoint_stage="tool_started",
        checkpoint_state=started_payload,
    ):
        return None

    try:
        result = await run_tool(
            tool_call,
            timeout_seconds=settings.tool_timeout_seconds,
            mcp_servers_json=runtime_mcp_servers_json if settings.mcp_enabled else "[]",
        )
    except ToolError as exc:
        failed_payload = {
            "tool_call_id": tool_call.tool_call_id,
            "name": tool_call.name,
            "status": "failed",
            "risk_level": tool_call.risk_level,
            "error_code": exc.error_code,
            "message": exc.safe_message,
        }
        await publish_event_after_commit(
            redis,
            run_id,
            "tool.failed",
            failed_payload,
            checkpoint_stage="tool_failed",
            checkpoint_state=failed_payload,
        )
        raise RuntimeError(str(exc)) from exc

    if await cancel_requested(run_id, redis):
        await finalize_cancelled(run_id, "", redis)
        return None

    violation = inspect_egress(result.content)
    if violation is not None:
        failed_payload = {
            "tool_call_id": tool_call.tool_call_id,
            "name": tool_call.name,
            "status": "failed",
            "risk_level": tool_call.risk_level,
            "error_code": "TOOL_DLP_BLOCKED",
            "rule_id": violation.rule_id,
            "content_hash": violation.content_hash,
            "message": "工具结果触发出站 DLP",
        }
        await publish_event_after_commit(
            redis,
            run_id,
            "tool.failed",
            failed_payload,
            checkpoint_stage="tool_dlp_blocked",
            checkpoint_state=failed_payload,
        )
        raise RuntimeError(f"TOOL_DLP_BLOCKED:{violation.rule_id}:{violation.content_hash}")

    completed_payload = {
        "tool_call_id": tool_call.tool_call_id,
        "name": tool_call.name,
        "status": "completed",
        "risk_level": tool_call.risk_level,
        "result_preview": result.content,
    }
    if not await publish_event_after_commit(
        redis,
        run_id,
        "tool.completed",
        completed_payload,
        checkpoint_stage="after_tool",
        checkpoint_state=completed_payload,
    ):
        return None
    return messages + [build_tool_result_context(original_content, tool_call, result)]


async def maybe_apply_skill_context(
    run_id: str,
    original_content: str,
    messages: list[dict[str, str]],
    redis: Redis,
    *,
    org_id: str,
    user_id: str,
) -> list[dict[str, str]] | None:
    if not settings.skill_enabled:
        return messages
    try:
        async with session_factory() as session:
            skills = await load_skills(
                session,
                root_dir=settings.skill_root_dir,
                org_id=org_id,
                user_id=user_id,
                max_content_chars=settings.skill_max_content_chars,
            )
    except Exception as exc:  # noqa: BLE001
        failed_payload = {
            "status": "failed",
            "error_code": "SKILL_LOAD_FAILED",
            "message": "Skill 加载失败",
        }
        await publish_event_after_commit(
            redis,
            run_id,
            "skill.failed",
            failed_payload,
            checkpoint_stage="skill_failed",
            checkpoint_state=failed_payload,
        )
        raise RuntimeError("SKILL_LOAD_FAILED") from exc
    matches = select_matching_skills(
        skills, original_content, max_matches=settings.skill_max_matches
    )
    if not matches:
        return messages
    for match in matches:
        violation = inspect_egress(match.skill.content)
        if violation is not None:
            # Skill 内容会被作为 system context 出站到模型；命中 DLP 时只能记录规则和
            # 哈希，不能把 Skill 原文写入事件、Checkpoint 或异常消息。
            failed_payload = {
                "skill_key": match.skill.skill_key,
                "scope": match.skill.scope,
                "version": match.skill.version,
                "status": "failed",
                "error_code": "SKILL_DLP_BLOCKED",
                "rule_id": violation.rule_id,
                "content_hash": violation.content_hash,
                "message": "Skill 内容触发出站 DLP",
            }
            await publish_event_after_commit(
                redis,
                run_id,
                "skill.failed",
                failed_payload,
                checkpoint_stage="skill_dlp_blocked",
                checkpoint_state=failed_payload,
            )
            raise RuntimeError(f"SKILL_DLP_BLOCKED:{violation.rule_id}:{violation.content_hash}")
    for match in matches:
        payload = {
            "skill_key": match.skill.skill_key,
            "scope": match.skill.scope,
            "name": match.skill.name,
            "version": match.skill.version,
            "reason": match.reason,
            "status": "matched",
            "content_hash": match.skill.content_sha256,
        }
        if not await publish_event_after_commit(
            redis,
            run_id,
            "skill.matched",
            payload,
            checkpoint_stage="skill_matched",
            checkpoint_state=payload,
        ):
            return None
    context = build_skill_context(matches)
    return insert_system_context(messages, context)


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
            thread = await session.get(Thread, run.thread_id)
            if input_message is None or output_message is None:
                raise RuntimeError("RUN_MESSAGE_MISSING")
            if thread is None:
                raise RuntimeError("RUN_THREAD_MISSING")
            org_id = thread.org_id
            user_id = run.user_id
            input_sequence = input_message.sequence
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

        provider = build_provider(settings)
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
        async with session_factory() as memory_session:
            runtime_messages = await build_memory_context_messages(
                memory_session,
                thread_id=thread.id,
                org_id=org_id,
                user_id=user_id,
                current_sequence=input_sequence,
                provider=provider,
                settings=memory_settings(),
            )
        memory_violation = inspect_egress("\n".join(item["content"] for item in runtime_messages))
        if memory_violation is not None:
            raise RuntimeError(
                f"MEMORY_DLP_BLOCKED:{memory_violation.rule_id}:{memory_violation.content_hash}"
            )
        async with session_factory() as history_session:
            runtime_messages, history_payload = await build_history_retrieval_context(
                history_session,
                thread_id=thread.id,
                org_id=org_id,
                user_id=user_id,
                current_sequence=input_sequence,
                original_content=input_message.content,
                provider=provider,
                settings=history_settings(),
                messages=runtime_messages,
            )
        if history_payload is not None:
            try:
                await record_history_retrieval(
                    redis,
                    run_id=run_id,
                    thread_id=thread.id,
                    org_id=org_id,
                    user_id=user_id,
                    trigger_reason=str(history_payload.get("trigger_reason") or "history_hint"),
                    original_content=input_message.content,
                    payload=history_payload,
                )
            except Exception:  # noqa: BLE001
                # 历史召回只是上下文增强，审计写失败不能阻断主 Run。
                history_payload = None
        skill_messages = await maybe_apply_skill_context(
            run_id,
            input_message.content,
            runtime_messages,
            redis,
            org_id=org_id,
            user_id=user_id,
        )
        if skill_messages is None:
            return
        tool_messages = await maybe_run_tool_loop(
            run_id,
            input_message.content,
            skill_messages,
            redis,
            org_id=org_id,
        )
        if tool_messages is None:
            return
        content = ""
        buffer = ""
        last_flush = asyncio.get_running_loop().time()
        last_draft_flush = last_flush
        bytes_since_draft = 0
        async for delta in provider.stream(tool_messages):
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
        await postprocess_memory(
            run_id,
            thread.id,
            org_id,
            user_id,
            input_message.content,
            content,
            provider,
        )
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


async def postprocess_memory(
    run_id: str,
    thread_id: str,
    org_id: str,
    user_id: str,
    user_content: str,
    assistant_content: str,
    provider: Any,
) -> None:
    try:
        async with session_factory() as session:
            await refresh_thread_summary(
                session,
                thread_id=thread_id,
                provider=provider,
                settings=memory_settings(),
            )
            await extract_and_store_long_memories(
                session,
                org_id=org_id,
                user_id=user_id,
                run_id=run_id,
                messages=[
                    {"role": "user", "content": user_content},
                    {"role": "assistant", "content": assistant_content},
                ],
                provider=provider,
                settings=memory_settings(),
            )
            await refresh_history_search_index(
                session,
                run_id=run_id,
                thread_id=thread_id,
                org_id=org_id,
                user_id=user_id,
                settings=history_settings(),
            )
            await session.commit()
    except Exception:  # noqa: BLE001
        # 记忆后处理不能反向污染已经成功的 Run；失败只影响后续上下文优化。
        return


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
        "MEMORY_DLP_BLOCKED",
        "TOOL_DLP_BLOCKED",
        "TOOL_NOT_FOUND",
        "TOOL_TIMEOUT",
        "TOOL_FAILED",
        "TOOL_APPROVAL_REQUIRED",
        "TOOL_ARGUMENT_INVALID",
        "MCP_CONFIG_INVALID",
        "MCP_SERVER_NOT_FOUND",
        "MCP_TOOL_INVALID",
        "MCP_TOOL_FAILED",
        "MCP_TIMEOUT",
        "MCP_CONNECTION_FAILED",
        "MCP_PROTOCOL_ERROR",
        "MCP_HTTP_ERROR",
        "MCP_URL_INVALID",
        "MCP_URL_CREDENTIAL_FORBIDDEN",
        "MCP_HTTP_FORBIDDEN",
        "MCP_HOST_NOT_ALLOWED",
        "MCP_PRIVATE_HOST_BLOCKED",
        "MCP_METADATA_BLOCKED",
        "MCP_DNS_FAILED",
        "MCP_CIRCUIT_OPEN",
        "SKILL_LOAD_FAILED",
        "SKILL_DLP_BLOCKED",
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
    is_dlp = raw_code in {
        "DLP_BLOCKED",
        "MEMORY_DLP_BLOCKED",
        "TOOL_DLP_BLOCKED",
        "SKILL_DLP_BLOCKED",
    }
    dlp_rule = dlp_parts[1] if is_dlp and len(dlp_parts) > 1 else None
    dlp_hash = dlp_parts[2] if is_dlp and len(dlp_parts) > 2 else None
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
            if raw_code == "TOOL_APPROVAL_REQUIRED":
                run.error_message = "工具需要人工审批"
            elif raw_code == "TOOL_TIMEOUT":
                run.error_message = "工具执行超时"
            elif raw_code == "TOOL_NOT_FOUND":
                run.error_message = "未找到可用工具"
            elif raw_code == "TOOL_ARGUMENT_INVALID":
                run.error_message = "工具参数不合法"
            elif raw_code.startswith("MCP_"):
                run.error_message = "MCP 工具调用失败"
            elif raw_code == "SKILL_LOAD_FAILED":
                run.error_message = "Skill 加载失败"
            elif raw_code == "SKILL_DLP_BLOCKED" and dlp_rule:
                run.error_message = f"Skill 内容被规则 {dlp_rule} 阻断"
            elif raw_code == "TOOL_DLP_BLOCKED" and dlp_rule:
                run.error_message = f"工具出站内容被规则 {dlp_rule} 阻断"
            elif dlp_rule:
                run.error_message = f"出站内容被规则 {dlp_rule} 阻断"
            else:
                run.error_message = "Agent运行失败"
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
