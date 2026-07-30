from collections.abc import AsyncIterator

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from tagent_agent_api.models import (
    Base,
    HistorySearchIndex,
    Message,
    Run,
    RunEvent,
    Thread,
    ThreadSummary,
)
from tagent_agent_worker.history import (
    HistoryRetrievalSettingsView,
    build_history_retrieval_context,
    refresh_history_search_index,
)
from tagent_agent_worker.providers import ModelProvider


class _Provider(ModelProvider):
    async def stream(
        self, messages: list[dict[str, str]], config: dict[str, object] | None = None
    ) -> AsyncIterator[str]:
        yield "[]"

    def count_tokens(self, messages: list[dict[str, str]]) -> int:
        return sum(len(item["content"]) for item in messages)


def _settings() -> HistoryRetrievalSettingsView:
    return HistoryRetrievalSettingsView(
        history_retrieval_enabled=True,
        history_retrieval_scope="thread",
        history_retrieval_max_results=5,
        history_retrieval_max_snippet_chars=120,
        history_retrieval_min_score=20,
        history_retrieval_cross_thread_enabled=False,
        context_recent_messages=2,
        context_max_tokens=400,
    )


async def test_历史索引会抽取代码配置报错决策和工具结果() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        thread = Thread(id="thread-1", org_id="default", user_id="user-1")
        session.add(thread)
        session.add(
            Run(
                id="run-1",
                thread_id="thread-1",
                user_id="user-1",
                input_message_id="in-1",
                output_message_id="out-1",
                idempotency_key="key",
                request_hash="hash",
            )
        )
        session.add(
            Message(
                id="in-1",
                thread_id="thread-1",
                run_id="run-1",
                role="user",
                content="请记录下面的配置和报错",
                status="completed",
                sequence=1,
            )
        )
        session.add(
            Message(
                id="out-1",
                thread_id="thread-1",
                run_id="run-1",
                role="assistant",
                content=(
                    "```python\nprint('hello')\n```\n"
                    "BASE_URL=https://api.example.com\n"
                    "最终决定改成 mock\n"
                    "报错：ConnectionError"
                ),
                status="completed",
                sequence=2,
            )
        )
        session.add(
            RunEvent(
                id="event-1",
                run_id="run-1",
                thread_id="thread-1",
                seq=3,
                event_type="tool.completed",
                payload={
                    "tool_call_id": "tool-1",
                    "name": "calculator",
                    "status": "completed",
                    "risk_level": "low",
                    "result_preview": "端口 8080",
                },
            )
        )
        await session.commit()

        await refresh_history_search_index(
            session,
            run_id="run-1",
            thread_id="thread-1",
            org_id="default",
            user_id="user-1",
            settings=_settings(),
        )
        rows = list(await session.scalars(select(HistorySearchIndex)))

    source_types = {row.source_type for row in rows if row.status == "active"}
    assert {"code", "config", "decision", "error", "tool_result"} <= source_types
    await engine.dispose()


async def test_历史召回会插入system块并过滤最近消息与旧摘要范围() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        session.add(Thread(id="thread-1", org_id="default", user_id="user-1"))
        session.add(
            ThreadSummary(
                id="summary-1",
                thread_id="thread-1",
                covered_until_sequence=2,
                summary="旧摘要",
                token_estimate=10,
                checksum="hash",
            )
        )
        session.add(
            Message(
                id="recent-message",
                thread_id="thread-1",
                role="user",
                content="刚才的消息",
                status="completed",
                sequence=3,
            )
        )
        session.add(
            HistorySearchIndex(
                id="index-1",
                org_id="default",
                user_id="user-1",
                thread_id="thread-1",
                message_id="old-message",
                run_id="run-old",
                sequence=1,
                role="assistant",
                source_type="config",
                snippet="BASE_URL=https://api.example.com",
                content_hash="hash-1",
                status="active",
                keywords=["base_url", "https://api.example.com"],
            )
        )
        session.add(
            HistorySearchIndex(
                id="index-2",
                org_id="default",
                user_id="user-1",
                thread_id="thread-1",
                message_id="recent-message",
                run_id="run-old",
                sequence=3,
                role="user",
                source_type="reference",
                snippet="这条最近消息不应再次召回",
                content_hash="hash-2",
                status="active",
                keywords=["最近消息"],
            )
        )
        session.add(
            HistorySearchIndex(
                id="index-3",
                org_id="default",
                user_id="user-1",
                thread_id="thread-2",
                message_id="other-thread",
                run_id="run-other",
                sequence=4,
                role="assistant",
                source_type="config",
                snippet="SHOULD_NOT_APPEAR=1",
                content_hash="hash-3",
                status="active",
                keywords=["should_not_appear"],
            )
        )
        await session.commit()

        context, payload = await build_history_retrieval_context(
            session,
            thread_id="thread-1",
            org_id="default",
            user_id="user-1",
            current_sequence=3,
            original_content="你刚才说的 BASE_URL 是多少？",
            provider=_Provider(),
            settings=_settings(),
            messages=[
                {"role": "system", "content": "下面是平台记忆上下文。"},
                {"role": "user", "content": "你刚才说的 BASE_URL 是多少？"},
            ],
        )

    assert payload is not None
    assert payload["injected_count"] == 1
    assert context[1]["content"].startswith("以下是历史原文检索命中")
    assert "BASE_URL=https://api.example.com" in context[1]["content"]
    assert "这条最近消息不应再次召回" not in context[1]["content"]
    assert "SHOULD_NOT_APPEAR" not in context[1]["content"]
    await engine.dispose()


async def test_DLP片段只落拒绝状态不进入召回() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        session.add(Thread(id="thread-1", org_id="default", user_id="user-1"))
        session.add(
            Run(
                id="run-1",
                thread_id="thread-1",
                user_id="user-1",
                input_message_id="in-1",
                output_message_id="out-1",
                idempotency_key="key",
                request_hash="hash",
            )
        )
        session.add(
            Message(
                id="out-1",
                thread_id="thread-1",
                run_id="run-1",
                role="assistant",
                content="Bearer abcdefghijklmnopqrstuvwxyz123456",
                status="completed",
                sequence=1,
            )
        )
        await session.commit()

        await refresh_history_search_index(
            session,
            run_id="run-1",
            thread_id="thread-1",
            org_id="default",
            user_id="user-1",
            settings=_settings(),
        )
        rows = list(await session.scalars(select(HistorySearchIndex)))

    assert rows[0].status == "rejected"
    assert rows[0].snippet == ""
    assert rows[0].blocked_rule_id == "BEARER_TOKEN"
    await engine.dispose()
