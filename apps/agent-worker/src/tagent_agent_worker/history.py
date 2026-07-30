from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, timedelta
from typing import Any

from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from uuid6 import uuid7

from tagent_agent_api.events import append_event, publish_realtime_event
from tagent_agent_api.models import (
    HistoryRetrievalEvent,
    HistorySearchIndex,
    Message,
    Run,
    RunEvent,
    ThreadSummary,
    now_utc,
)

from .config import get_worker_settings
from .database import session_factory
from .dlp import PATTERNS, inspect_egress
from .providers import ModelProvider

RuntimeMessage = dict[str, str]

_HISTORY_TRIGGER_RE = re.compile(
    r"(之前|上次|刚才|你说过|还记得|那个|继续|找回|原文|复述|回忆|前面|上一条|再说一遍)"
)
_STRONG_DETAIL_HINT_RE = re.compile(r"(代码|配置|报错|错误|端口|URL|模型|命令|参数|数字|原文)")
_CODE_BLOCK_RE = re.compile(r"```(?:[\w.+-]+)?\s*\n(?P<body>.*?)```", re.S)
_INLINE_CODE_RE = re.compile(r"`([^`\n]{2,120})`")
_URL_RE = re.compile(r"https?://[^\s`]+", re.I)
_PORT_RE = re.compile(r"\b\d{2,5}\b")
_MODEL_RE = re.compile(
    r"\b(?:claude|sonnet|haiku|opus|gpt|gemini|qwen|llama|mistral|deepseek|gemma)\b",
    re.I,
)
_CONFIG_LINE_RE = re.compile(
    r"^\s*(?:[A-Za-z_][A-Za-z0-9_./-]{1,80}\s*[:=]\s*.+|--[A-Za-z0-9_-]+(?:=.+)?|[A-Za-z_][A-Za-z0-9_./-]{1,80}\s+[A-Za-z0-9_./-]+)$"
)
_ERROR_LINE_RE = re.compile(r"(报错|错误|exception|traceback|failed|failure|error|panic)", re.I)
_DECISION_LINE_RE = re.compile(r"(决定|结论|最终|采用|改成|切换|确认|我们就)", re.I)
_INSTRUCTION_LINE_RE = re.compile(
    r"(记住|以后|下次|不要|之前|上次|刚才|你说过|还记得|继续|原文)", re.I
)
_STOPWORDS = {
    "the",
    "and",
    "for",
    "with",
    "this",
    "that",
    "from",
    "your",
    "you",
    "我",
    "我们",
    "他们",
    "但是",
    "然后",
    "以及",
    "可以",
    "一个",
}
_TOKEN_RE = re.compile(
    r"https?://[^\s`]+|[A-Za-z_][A-Za-z0-9_.-]{1,}|[\u4e00-\u9fff]{2,6}|\d+(?:\.\d+){1,3}"
)


@dataclass(frozen=True)
class HistoryRetrievalSettingsView:
    history_retrieval_enabled: bool
    history_retrieval_scope: str
    history_retrieval_max_results: int
    history_retrieval_max_snippet_chars: int
    history_retrieval_min_score: int
    history_retrieval_cross_thread_enabled: bool
    context_recent_messages: int
    context_max_tokens: int


@dataclass(frozen=True)
class HistorySource:
    thread_id: str
    message_id: str
    run_id: str
    sequence: int
    role: str
    source_type: str
    content: str
    created_at: Any


@dataclass(frozen=True)
class HistorySnippetCandidate:
    thread_id: str
    message_id: str
    run_id: str
    sequence: int
    role: str
    source_type: str
    snippet: str
    content_hash: str
    keywords: list[str]
    created_at: Any
    blocked_rule_id: str | None = None


@dataclass(frozen=True)
class HistoryRetrievalHit:
    thread_id: str
    message_id: str
    run_id: str
    sequence: int
    role: str
    source_type: str
    score: int
    snippet: str
    content_hash: str
    filter_reasons: list[str]
    selected: bool
    created_at: str


def insert_system_context(
    messages: list[RuntimeMessage], context: RuntimeMessage | None
) -> list[RuntimeMessage]:
    """把新的 system 块插入到现有 system 前缀之后。

    这样可以保持 ``memory_context -> history_retrieval -> skill_context`` 的层级顺序，
    同时仍然把所有 system 指令放在对话主体之前。
    """

    if context is None:
        return messages
    index = 0
    while index < len(messages) and messages[index].get("role") == "system":
        index += 1
    return [*messages[:index], context, *messages[index:]]


def _normalize_text(text: str) -> str:
    return re.sub(r"[ \t]+", " ", text.replace("\r\n", "\n").replace("\r", "\n")).strip()


def _safe_preview(text: str, max_chars: int) -> str:
    preview = _normalize_text(text)
    if len(preview) <= max_chars:
        return preview
    return preview[: max_chars - 1].rstrip() + "…"


def _audit_preview(text: str, max_chars: int) -> str:
    """审计预览必须先脱敏再截断，避免把用户输入里的密钥片段落库。"""

    preview = _normalize_text(text)
    for pattern in PATTERNS.values():
        preview = pattern.sub("[已脱敏]", preview)
    if len(preview) <= max_chars:
        return preview
    return preview[: max_chars - 1].rstrip() + "…"


def _content_hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _extract_keywords(text: str, *, max_keywords: int = 12) -> list[str]:
    keywords: list[str] = []
    for token in _TOKEN_RE.findall(text):
        normalized = token.lower()
        if normalized in _STOPWORDS:
            continue
        if len(normalized) <= 1:
            continue
        if normalized not in keywords:
            keywords.append(normalized)
        if len(keywords) >= max_keywords:
            break
    return keywords


def _has_detail_signal(text: str) -> bool:
    return bool(
        _CODE_BLOCK_RE.search(text)
        or _INLINE_CODE_RE.search(text)
        or _URL_RE.search(text)
        or _PORT_RE.search(text)
        or _MODEL_RE.search(text)
        or _CONFIG_LINE_RE.search(text)
        or _ERROR_LINE_RE.search(text)
        or _DECISION_LINE_RE.search(text)
        or _INSTRUCTION_LINE_RE.search(text)
    )


def _build_source_candidates(
    source: HistorySource, max_snippet_chars: int
) -> list[HistorySnippetCandidate]:
    text = _normalize_text(source.content)
    if not text:
        return []

    snippets: list[tuple[str, str]] = []
    seen: set[str] = set()

    def add_candidate(source_type: str, raw_snippet: str) -> None:
        snippet = _safe_preview(raw_snippet, max_snippet_chars)
        if not snippet:
            return
        signature = f"{source_type}\0{snippet}"
        if signature in seen:
            return
        seen.add(signature)
        snippets.append((source_type, snippet))

    for match in _CODE_BLOCK_RE.finditer(source.content):
        body = _normalize_text(match.group("body"))
        if body:
            add_candidate("code", body)

    for inline in _INLINE_CODE_RE.findall(source.content):
        add_candidate("code", inline)

    for line in source.content.splitlines():
        stripped = _normalize_text(line)
        if not stripped:
            continue
        if _ERROR_LINE_RE.search(stripped):
            add_candidate("error", stripped)
        if _DECISION_LINE_RE.search(stripped):
            add_candidate("decision", stripped)
        if _INSTRUCTION_LINE_RE.search(stripped):
            add_candidate("instruction", stripped)
        if (
            _CONFIG_LINE_RE.search(stripped)
            or _URL_RE.search(stripped)
            or _MODEL_RE.search(stripped)
        ):
            add_candidate("config", stripped)

    if not snippets and source.source_type == "tool_result":
        add_candidate("tool_result", text)

    if not snippets and _has_detail_signal(text):
        add_candidate("reference", text)

    if not snippets:
        return []

    result: list[HistorySnippetCandidate] = []
    for source_type, snippet in snippets:
        result.append(
            HistorySnippetCandidate(
                thread_id=source.thread_id,
                message_id=source.message_id,
                run_id=source.run_id,
                sequence=source.sequence,
                role=source.role,
                source_type=source_type,
                snippet=snippet,
                content_hash=_content_hash(snippet),
                keywords=_extract_keywords(snippet),
                created_at=source.created_at,
            )
        )
    return result


def _history_query_terms(content: str) -> list[str]:
    terms: list[str] = []
    for token in _TOKEN_RE.findall(content):
        normalized = token.lower()
        if normalized in _STOPWORDS or len(normalized) <= 1:
            continue
        if normalized not in terms:
            terms.append(normalized)
    for marker in ("之前", "上次", "刚才", "你说过", "还记得", "那个", "继续", "找回", "原文"):
        if marker in content and marker not in terms:
            terms.append(marker)
    return terms


def _should_retrieve_history(
    content: str, runtime_messages: Sequence[RuntimeMessage], settings: HistoryRetrievalSettingsView
) -> tuple[bool, str]:
    if not settings.history_retrieval_enabled:
        return False, "disabled"
    if _HISTORY_TRIGGER_RE.search(content):
        return True, "history_hint"
    if _STRONG_DETAIL_HINT_RE.search(content) and len(runtime_messages) >= max(
        4, settings.context_recent_messages
    ):
        return True, "detail_hint"
    return False, "idle"


def _build_history_prompt_block(
    selected: Sequence[HistoryRetrievalHit],
    *,
    max_snippet_chars: int,
) -> RuntimeMessage | None:
    if not selected:
        return None
    lines = [
        "以下是历史原文检索命中，只作为参考；若与当前用户输入冲突，以当前输入为准。",
    ]
    for item in selected:
        snippet = _safe_preview(item.snippet, max_snippet_chars)
        lines.append(
            f"- [thread_id={item.thread_id} message_id={item.message_id} sequence={item.sequence} "
            f"role={item.role} created_at={item.created_at}] {snippet}"
        )
    return {"role": "system", "content": "\n".join(lines)}


def _score_candidate(
    candidate: HistorySearchIndex,
    *,
    query_terms: Sequence[str],
    query_text: str,
    covered_until_sequence: int | None,
    recent_message_ids: set[str],
) -> tuple[int, list[str]]:
    reasons: list[str] = []
    if candidate.message_id in recent_message_ids:
        return -10_000, ["recent_message_covered"]
    if candidate.status != "active":
        return -10_000, [f"status_{candidate.status}"]

    score = 0
    if candidate.source_type in {"code", "config", "error", "decision", "tool_result"}:
        score += 10
        reasons.append("high_signal_source")

    if candidate.role == "assistant":
        score += 4
    elif candidate.role == "user":
        score += 3
    else:
        score += 2

    if covered_until_sequence is not None and candidate.sequence <= covered_until_sequence:
        if candidate.source_type in {"code", "config", "error", "decision", "tool_result"}:
            score += 2
            reasons.append("covered_by_summary_but_kept")
        else:
            score -= 12
            reasons.append("covered_by_summary")

    overlap = 0
    snippet_text = candidate.snippet.lower()
    for term in query_terms:
        if term and term in snippet_text:
            overlap += 1
            if term not in reasons:
                reasons.append(f"keyword:{term}")
        elif term and term in candidate.keywords:
            overlap += 1
            if f"keyword:{term}" not in reasons:
                reasons.append(f"keyword:{term}")

    score += overlap * 10

    if _URL_RE.search(candidate.snippet) and ("url" in query_text.lower() or "地址" in query_text):
        score += 8
        reasons.append("url_match")
    if _PORT_RE.search(candidate.snippet) and ("端口" in query_text or ":" in query_text):
        score += 8
        reasons.append("port_match")
    if _MODEL_RE.search(candidate.snippet) and (
        "模型" in query_text or "model" in query_text.lower()
    ):
        score += 8
        reasons.append("model_match")

    if _ERROR_LINE_RE.search(candidate.snippet) and ("报错" in query_text or "错误" in query_text):
        score += 8
        reasons.append("error_match")
    if _CONFIG_LINE_RE.search(candidate.snippet) and ("配置" in query_text or "=" in query_text):
        score += 6
        reasons.append("config_match")
    if _DECISION_LINE_RE.search(candidate.snippet) and (
        "决定" in query_text or "结论" in query_text
    ):
        score += 6
        reasons.append("decision_match")
    if _INSTRUCTION_LINE_RE.search(candidate.snippet) and (
        "记住" in query_text or "不要" in query_text or "以后" in query_text
    ):
        score += 6
        reasons.append("instruction_match")

    return score, reasons


async def _fetch_recent_message_ids(
    session: AsyncSession, *, thread_id: str, current_sequence: int, recent_count: int
) -> set[str]:
    rows = list(
        await session.scalars(
            select(Message)
            .where(
                Message.thread_id == thread_id,
                Message.sequence <= current_sequence,
                Message.status.in_(["completed", "streaming", "cancelled"]),
            )
            .order_by(Message.sequence)
        )
    )
    return {row.id for row in rows[-recent_count:]}


async def _fetch_thread_summary(session: AsyncSession, thread_id: str) -> ThreadSummary | None:
    summary: ThreadSummary | None = await session.scalar(
        select(ThreadSummary).where(ThreadSummary.thread_id == thread_id)
    )
    return summary


async def build_history_retrieval_context(
    session: AsyncSession,
    *,
    thread_id: str,
    org_id: str,
    user_id: str,
    current_sequence: int,
    original_content: str,
    provider: ModelProvider,
    settings: HistoryRetrievalSettingsView,
    messages: Sequence[RuntimeMessage],
) -> tuple[list[RuntimeMessage], dict[str, Any] | None]:
    should_retrieve, trigger_reason = _should_retrieve_history(original_content, messages, settings)
    if not should_retrieve:
        return list(messages), None
    return await _retrieve_history(
        session,
        thread_id=thread_id,
        org_id=org_id,
        user_id=user_id,
        current_sequence=current_sequence,
        original_content=original_content,
        provider=provider,
        settings=settings,
        trigger_reason=trigger_reason,
        messages=messages,
    )


async def _load_runtime_messages(
    session: AsyncSession, thread_id: str, current_sequence: int
) -> list[RuntimeMessage]:
    rows = list(
        await session.scalars(
            select(Message)
            .where(
                Message.thread_id == thread_id,
                Message.sequence <= current_sequence,
                Message.content != "",
                Message.status.in_(["completed", "streaming", "cancelled"]),
            )
            .order_by(Message.sequence)
        )
    )
    return [{"role": row.role, "content": row.content} for row in rows]


async def _retrieve_history(
    session: AsyncSession,
    *,
    thread_id: str,
    org_id: str,
    user_id: str,
    current_sequence: int,
    original_content: str,
    provider: ModelProvider,
    settings: HistoryRetrievalSettingsView,
    trigger_reason: str,
    messages: Sequence[RuntimeMessage],
) -> tuple[list[RuntimeMessage], dict[str, Any] | None]:
    summary = await _fetch_thread_summary(session, thread_id)
    covered_until = summary.covered_until_sequence if summary else None
    recent_message_ids = await _fetch_recent_message_ids(
        session,
        thread_id=thread_id,
        current_sequence=current_sequence,
        recent_count=settings.context_recent_messages,
    )
    if settings.history_retrieval_scope not in {"thread", "user"}:
        scope = "thread"
    else:
        scope = settings.history_retrieval_scope
    if scope == "thread" or not settings.history_retrieval_cross_thread_enabled:
        statement = select(HistorySearchIndex).where(
            HistorySearchIndex.org_id == org_id,
            HistorySearchIndex.user_id == user_id,
            HistorySearchIndex.thread_id == thread_id,
        )
    else:
        statement = select(HistorySearchIndex).where(
            HistorySearchIndex.org_id == org_id,
            HistorySearchIndex.user_id == user_id,
        )
    rows = list(await session.scalars(statement.order_by(HistorySearchIndex.sequence.desc())))
    query_terms = _history_query_terms(original_content)
    raw_candidates: list[tuple[int, HistorySearchIndex, list[str]]] = []
    for row in rows:
        score, reasons = _score_candidate(
            row,
            query_terms=query_terms,
            query_text=original_content,
            covered_until_sequence=covered_until,
            recent_message_ids=recent_message_ids,
        )
        if score < settings.history_retrieval_min_score:
            reasons = [*reasons, "below_threshold"]
        raw_candidates.append((score, row, reasons))

    filtered = [item for item in raw_candidates if item[0] >= settings.history_retrieval_min_score]
    filtered.sort(key=lambda item: (item[0], item[1].sequence, item[1].created_at), reverse=True)

    selected: list[HistoryRetrievalHit] = []
    candidate_payloads: list[dict[str, Any]] = []
    if filtered:
        base_messages = list(messages)
        for score, row, reasons in filtered:
            hit = HistoryRetrievalHit(
                thread_id=row.thread_id,
                message_id=row.message_id,
                run_id=row.run_id,
                sequence=row.sequence,
                role=row.role,
                source_type=row.source_type,
                score=score,
                snippet=_safe_preview(row.snippet, settings.history_retrieval_max_snippet_chars),
                content_hash=row.content_hash,
                filter_reasons=[reason for reason in reasons if reason != "below_threshold"],
                selected=False,
                created_at=row.created_at.astimezone(UTC).isoformat()
                if getattr(row.created_at, "tzinfo", None)
                else str(row.created_at),
            )
            candidate_payloads.append(
                {
                    "thread_id": hit.thread_id,
                    "message_id": hit.message_id,
                    "run_id": hit.run_id,
                    "sequence": hit.sequence,
                    "role": hit.role,
                    "source_type": hit.source_type,
                    "score": hit.score,
                    "snippet": hit.snippet,
                    "content_hash": hit.content_hash,
                    "filter_reasons": hit.filter_reasons,
                    "selected": False,
                }
            )
            if len(selected) >= settings.history_retrieval_max_results:
                continue
            next_hit = replace(hit, selected=True)
            prompt_block = _build_history_prompt_block(
                [
                    *selected,
                    next_hit,
                ],
                max_snippet_chars=settings.history_retrieval_max_snippet_chars,
            )
            if prompt_block is None:
                continue
            if provider.count_tokens([*base_messages, prompt_block]) > settings.context_max_tokens:
                continue
            selected.append(next_hit)
            candidate_payloads[-1]["selected"] = True

    prompt_block = _build_history_prompt_block(
        selected, max_snippet_chars=settings.history_retrieval_max_snippet_chars
    )
    if prompt_block is not None:
        messages = insert_system_context(list(messages), prompt_block)

    return list(messages), {
        "trigger_reason": trigger_reason,
        "candidate_count": len(candidate_payloads),
        "injected_count": len(selected),
        "hits": candidate_payloads,
    }


async def _find_run(session: AsyncSession, run_id: str) -> Run | None:
    return await session.get(Run, run_id, with_for_update=True)


async def refresh_history_search_index(
    session: AsyncSession,
    *,
    run_id: str,
    thread_id: str,
    org_id: str,
    user_id: str,
    settings: HistoryRetrievalSettingsView,
) -> None:
    """从本轮成功 Run 的原文派生可检索片段。

    只索引最终落库的用户/助手消息以及工具完成事件，避免把未完成草稿和临时状态
    写入检索层。Worker 重试时按内容哈希幂等更新，已经隐藏/删除的片段不会被重新激活。
    """

    messages = list(
        await session.scalars(
            select(Message)
            .where(
                Message.run_id == run_id,
                Message.thread_id == thread_id,
                Message.status.in_(["completed", "cancelled"]),
            )
            .order_by(Message.sequence)
        )
    )
    tool_events = list(
        await session.scalars(
            select(RunEvent)
            .where(RunEvent.run_id == run_id, RunEvent.event_type == "tool.completed")
            .order_by(RunEvent.seq)
        )
    )

    sources: list[HistorySource] = [
        HistorySource(
            thread_id=thread_id,
            message_id=message.id,
            run_id=run_id,
            sequence=message.sequence,
            role=message.role,
            source_type=f"{message.role}_message",
            content=message.content,
            created_at=message.created_at,
        )
        for message in messages
        if message.content
    ]
    for event in tool_events:
        result_preview = str((event.payload or {}).get("result_preview") or "")
        if not result_preview:
            continue
        sources.append(
            HistorySource(
                thread_id=thread_id,
                message_id=str((event.payload or {}).get("tool_call_id") or event.id)[:36],
                run_id=run_id,
                sequence=event.seq,
                role="tool",
                source_type="tool_result",
                content=result_preview,
                created_at=event.occurred_at,
            )
        )

    if not sources:
        return

    source_ids = [source.message_id for source in sources]
    existing_rows = list(
        await session.scalars(
            select(HistorySearchIndex).where(
                HistorySearchIndex.org_id == org_id,
                HistorySearchIndex.user_id == user_id,
                HistorySearchIndex.thread_id == thread_id,
                HistorySearchIndex.message_id.in_(source_ids),
            )
        )
    )
    existing_by_key = {
        (row.message_id, row.content_hash, row.source_type): row for row in existing_rows
    }
    current_keys_by_message: dict[str, set[tuple[str, str]]] = {}

    for source in sources:
        candidates = _build_source_candidates(source, settings.history_retrieval_max_snippet_chars)
        current_keys: set[tuple[str, str]] = set()
        for candidate in candidates:
            key = (candidate.content_hash, candidate.source_type)
            current_keys.add(key)
            row = existing_by_key.get(
                (candidate.message_id, candidate.content_hash, candidate.source_type)
            )
            if row is not None:
                if row.status in {"deleted", "hidden"}:
                    continue
                row.run_id = candidate.run_id
                row.sequence = candidate.sequence
                row.role = candidate.role
                row.snippet = candidate.snippet
                row.keywords = candidate.keywords
                row.status = "active" if candidate.blocked_rule_id is None else "rejected"
                row.blocked_rule_id = candidate.blocked_rule_id
                row.updated_at = now_utc()
                continue
            if candidate.blocked_rule_id is None:
                violation = inspect_egress(candidate.snippet)
                if violation is not None:
                    candidate = HistorySnippetCandidate(
                        **{
                            **candidate.__dict__,
                            "blocked_rule_id": violation.rule_id,
                            "snippet": "",
                            "keywords": [],
                        }
                    )
            session.add(
                HistorySearchIndex(
                    id=str(uuid7()),
                    org_id=org_id,
                    user_id=user_id,
                    thread_id=thread_id,
                    message_id=candidate.message_id,
                    run_id=candidate.run_id,
                    sequence=candidate.sequence,
                    role=candidate.role,
                    source_type=candidate.source_type,
                    snippet=candidate.snippet if candidate.blocked_rule_id is None else "",
                    content_hash=candidate.content_hash,
                    status="active" if candidate.blocked_rule_id is None else "rejected",
                    keywords=candidate.keywords if candidate.blocked_rule_id is None else [],
                    blocked_rule_id=candidate.blocked_rule_id,
                )
            )
        current_keys_by_message[source.message_id] = current_keys

    for row in existing_rows:
        current_keys = current_keys_by_message.get(row.message_id, set())
        if (row.content_hash, row.source_type) not in current_keys and row.status == "active":
            row.status = "hidden"
            row.updated_at = now_utc()


async def record_history_retrieval(
    redis: Redis,
    *,
    run_id: str,
    thread_id: str,
    org_id: str,
    user_id: str,
    trigger_reason: str,
    original_content: str,
    payload: dict[str, Any],
) -> bool:
    async with session_factory() as session:
        run = await _find_run(session, run_id)
        if run is None or run.status not in {"running", "cancelling"}:
            return False
        selected_hits = [item for item in payload.get("hits") or [] if item.get("selected")]
        event = HistoryRetrievalEvent(
            id=str(uuid7()),
            org_id=org_id,
            user_id=user_id,
            thread_id=thread_id,
            run_id=run_id,
            query_hash=_content_hash(original_content),
            query_preview=_audit_preview(original_content, 200),
            trigger_reason=trigger_reason,
            candidate_count=len(payload.get("hits") or []),
            injected_count=len(selected_hits),
            payload=payload,
        )
        session.add(event)
        run.lease_expires_at = now_utc() + timedelta(
            seconds=get_worker_settings().run_lease_seconds
        )
        event_payload = {
            "injected_count": event.injected_count,
            "hits": [
                {
                    "message_id": str(item.get("message_id") or ""),
                    "thread_id": str(item.get("thread_id") or thread_id),
                    "run_id": str(item.get("run_id") or run_id),
                    "sequence": int(item.get("sequence") or 0),
                    "role": str(item.get("role") or "assistant"),
                    "score": int(item.get("score") or 0),
                    "snippet": str(item.get("snippet") or ""),
                    "source_type": str(item.get("source_type") or ""),
                    "content_hash": str(item.get("content_hash") or ""),
                    "filter_reasons": [str(value) for value in item.get("filter_reasons") or []],
                    "selected": True,
                }
                for item in selected_hits
            ],
        }
        run_event = await append_event(session, run, "history.retrieved", event_payload)
        run.lease_expires_at = now_utc() + timedelta(
            seconds=get_worker_settings().run_lease_seconds
        )
        await session.commit()
    await publish_realtime_event(redis, run_event)
    return True
