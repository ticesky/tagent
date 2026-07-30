from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from uuid6 import uuid7

from tagent_agent_api.models import (
    MemoryAuditEvent,
    Message,
    ThreadSummary,
    UserMemory,
    now_utc,
)

from .dlp import inspect_egress
from .providers import ModelProvider

RuntimeMessage = dict[str, str]


@dataclass(frozen=True)
class MemorySettingsView:
    memory_enabled: bool
    long_memory_enabled: bool
    memory_max_items: int
    context_max_tokens: int
    context_recent_messages: int
    summary_trigger_tokens: int
    summary_target_tokens: int


def _estimate_tokens(provider: ModelProvider, messages: list[RuntimeMessage]) -> int:
    return provider.count_tokens(messages)


async def build_memory_context_messages(
    session: AsyncSession,
    *,
    thread_id: str,
    org_id: str,
    user_id: str,
    current_sequence: int,
    provider: ModelProvider,
    settings: MemorySettingsView,
) -> list[RuntimeMessage]:
    rows = list(
        await session.scalars(
            select(Message)
            .where(Message.thread_id == thread_id, Message.sequence <= current_sequence)
            .order_by(Message.sequence)
        )
    )
    history = [
        {"role": row.role, "content": row.content}
        for row in rows
        if row.content and row.status in {"completed", "streaming"}
    ]
    if not settings.memory_enabled:
        return history

    prefix = await _build_memory_prefix(
        session,
        thread_id=thread_id,
        org_id=org_id,
        user_id=user_id,
        settings=settings,
    )
    full_context = prefix + history
    if _estimate_tokens(provider, full_context) <= settings.context_max_tokens:
        return full_context

    recent_count = max(2, settings.context_recent_messages)
    recent = history[-recent_count:]
    # 压缩只替换旧消息进入模型上下文；messages 表完整历史仍保留，后续 RAG/历史检索可精确找回。
    return prefix + recent


async def _build_memory_prefix(
    session: AsyncSession,
    *,
    thread_id: str,
    org_id: str,
    user_id: str,
    settings: MemorySettingsView,
) -> list[RuntimeMessage]:
    blocks: list[str] = []
    if settings.long_memory_enabled:
        memories = list(
            await session.scalars(
                select(UserMemory)
                .where(
                    UserMemory.org_id == org_id,
                    UserMemory.user_id == user_id,
                    UserMemory.status == "active",
                )
                .order_by(UserMemory.updated_at.desc())
                .limit(settings.memory_max_items)
            )
        )
        memory_lines: list[str] = []
        for memory in memories:
            violation = inspect_egress(memory.content)
            if violation is None:
                memory_lines.append(f"- [{memory.memory_type}] {memory.content}")
        if memory_lines:
            blocks.append("用户长期记忆：\n" + "\n".join(memory_lines))

    summary = await session.scalar(
        select(ThreadSummary).where(ThreadSummary.thread_id == thread_id)
    )
    if summary and summary.summary:
        violation = inspect_egress(summary.summary)
        if violation is None:
            blocks.append(
                f"当前会话短期摘要（覆盖到消息序号 {summary.covered_until_sequence}）：\n"
                f"{summary.summary}"
            )
    if not blocks:
        return []
    return [
        {
            "role": "system",
            "content": "\n\n".join(
                [
                    "下面是平台记忆上下文。它只用于延续用户意图；若与当前用户输入冲突，以当前输入为准。",
                    *blocks,
                ]
            ),
        }
    ]


async def refresh_thread_summary(
    session: AsyncSession,
    *,
    thread_id: str,
    provider: ModelProvider,
    settings: MemorySettingsView,
) -> None:
    if not settings.memory_enabled:
        return
    rows = list(
        await session.scalars(
            select(Message).where(Message.thread_id == thread_id).order_by(Message.sequence)
        )
    )
    completed = [row for row in rows if row.content and row.status in {"completed", "cancelled"}]
    messages = [{"role": row.role, "content": row.content} for row in completed]
    if _estimate_tokens(provider, messages) < settings.summary_trigger_tokens:
        return
    recent_count = max(2, settings.context_recent_messages)
    old_messages = completed[:-recent_count]
    if not old_messages:
        return
    summary_text = _summarize_messages(old_messages, settings.summary_target_tokens)
    checksum = hashlib.sha256(summary_text.encode()).hexdigest()
    covered_until = old_messages[-1].sequence
    existing = await session.scalar(
        select(ThreadSummary).where(ThreadSummary.thread_id == thread_id)
    )
    if existing is None:
        session.add(
            ThreadSummary(
                id=str(uuid7()),
                thread_id=thread_id,
                covered_until_sequence=covered_until,
                summary=summary_text,
                token_estimate=max(1, len(summary_text) // 4),
                checksum=checksum,
            )
        )
    else:
        # 摘要是覆盖式写入，不追加拼接；Worker 重试不会制造重复摘要。
        existing.covered_until_sequence = max(existing.covered_until_sequence, covered_until)
        existing.summary = summary_text
        existing.token_estimate = max(1, len(summary_text) // 4)
        existing.checksum = checksum
        existing.updated_at = now_utc()


def _summarize_messages(messages: Sequence[Message], target_tokens: int) -> str:
    lines: list[str] = []
    max_chars = max(400, target_tokens * 4)
    for message in messages:
        content = re.sub(r"\s+", " ", message.content).strip()
        if not content:
            continue
        lines.append(f"- {message.role}#{message.sequence}: {content[:300]}")
        if sum(len(line) for line in lines) >= max_chars:
            break
    return "\n".join(lines)[:max_chars]


async def extract_and_store_long_memories(
    session: AsyncSession,
    *,
    org_id: str,
    user_id: str,
    run_id: str,
    messages: list[RuntimeMessage],
    provider: ModelProvider,
    settings: MemorySettingsView,
) -> None:
    if not settings.memory_enabled or not settings.long_memory_enabled:
        return
    candidates = await _extract_memory_candidates(messages, provider)
    for candidate in candidates[: settings.memory_max_items]:
        content = candidate.get("content", "").strip()
        if not content:
            continue
        content_hash = hashlib.sha256(content.encode()).hexdigest()
        violation = inspect_egress(content)
        if violation is not None:
            session.add(
                MemoryAuditEvent(
                    id=str(uuid7()),
                    org_id=org_id,
                    user_id=user_id,
                    event_type="auto_extract",
                    result="dlp_blocked",
                    reason=violation.rule_id,
                    content_hash=content_hash,
                )
            )
            continue
        existing = await session.scalar(
            select(UserMemory).where(
                UserMemory.org_id == org_id,
                UserMemory.user_id == user_id,
                UserMemory.content_hash == content_hash,
            )
        )
        if existing:
            if existing.status == "deleted":
                continue
            existing.status = "active"
            existing.confidence = max(existing.confidence, int(candidate.get("confidence", 80)))
            existing.source_run_id = run_id
            existing.updated_at = now_utc()
            memory_id = existing.id
        else:
            memory = UserMemory(
                id=str(uuid7()),
                org_id=org_id,
                user_id=user_id,
                content=content,
                memory_type=candidate.get("memory_type", "fact")[:50] or "fact",
                confidence=int(candidate.get("confidence", 80)),
                source_run_id=run_id,
                content_hash=content_hash,
            )
            session.add(memory)
            memory_id = memory.id
        session.add(
            MemoryAuditEvent(
                id=str(uuid7()),
                org_id=org_id,
                user_id=user_id,
                memory_id=memory_id,
                event_type="auto_extract",
                content_hash=content_hash,
            )
        )


async def _extract_memory_candidates(
    messages: list[RuntimeMessage], provider: ModelProvider
) -> list[dict[str, Any]]:
    transcript = "\n".join(f"{item['role']}: {item['content']}" for item in messages[-6:])
    prompt = [
        {
            "role": "system",
            "content": (
                "请从对话中抽取值得长期记住的用户稳定偏好、事实或工作习惯。"
                "只输出 JSON 数组，每项包含 content、memory_type、confidence。"
                "不要抽取密码、密钥、临时任务和一次性闲聊。"
            ),
        },
        {"role": "user", "content": transcript},
    ]
    try:
        raw = ""
        async for delta in provider.stream(prompt, {"max_tokens": 512}):
            raw += delta
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            result = [item for item in parsed if isinstance(item, dict)]
            if result:
                return result
    except Exception:  # noqa: BLE001
        # Mock 模型或兼容网关可能不会严格返回 JSON；用保守启发式兜底，避免记忆链路阻断主 Run。
        return _heuristic_memory_candidates(messages)
    return _heuristic_memory_candidates(messages)


def _heuristic_memory_candidates(messages: list[RuntimeMessage]) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    patterns = [
        re.compile(r"(?:我叫|我的名字是)(?P<value>[\u4e00-\u9fa5A-Za-z0-9_-]{2,30})"),
        re.compile(r"(?:我喜欢|我偏好|我更喜欢)(?P<value>[^。！？\n]{2,80})"),
        re.compile(r"(?:以后|后续|下次)(?:都|请)?(?P<value>[^。！？\n]{4,100})"),
        re.compile(r"记住[:：]?(?P<value>[^。！？\n]{4,120})"),
    ]
    for message in messages:
        if message.get("role") != "user":
            continue
        content = message.get("content", "")
        for pattern in patterns:
            match = pattern.search(content)
            if match:
                value = match.group("value").strip(" ，,。")
                candidates.append(
                    {"content": value, "memory_type": "preference", "confidence": 70}
                )
    return candidates
