from collections.abc import AsyncIterator

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from tagent_agent_api.models import Base, Message, Thread, ThreadSummary, UserMemory
from tagent_agent_worker.memory import (
    MemorySettingsView,
    build_memory_context_messages,
    extract_and_store_long_memories,
)
from tagent_agent_worker.providers import ModelProvider


class _Provider(ModelProvider):
    async def stream(
        self, messages: list[dict[str, str]], config: dict[str, object] | None = None
    ) -> AsyncIterator[str]:
        yield "[]"

    def count_tokens(self, messages: list[dict[str, str]]) -> int:
        return sum(len(item["content"]) for item in messages)


def _settings() -> MemorySettingsView:
    return MemorySettingsView(
        memory_enabled=True,
        long_memory_enabled=True,
        memory_max_items=10,
        context_max_tokens=80,
        context_recent_messages=2,
        summary_trigger_tokens=50,
        summary_target_tokens=20,
    )


async def test_上下文压缩保留摘要最近消息和当前输入() -> None:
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
                summary="用户已经确定要做企业 Agent。",
                token_estimate=20,
                checksum="hash",
            )
        )
        session.add(
            UserMemory(
                id="memory-1",
                org_id="default",
                user_id="user-1",
                content="用户喜欢中文说明",
                memory_type="preference",
                content_hash="memory-hash",
            )
        )
        for index, content in enumerate(
            ["很早的长消息" * 20, "第二条长消息" * 20, "最近问题", "当前输入"],
            start=1,
        ):
            session.add(
                Message(
                    id=f"message-{index}",
                    thread_id="thread-1",
                    role="user",
                    content=content,
                    status="completed",
                    sequence=index,
                )
            )
        await session.commit()

        context = await build_memory_context_messages(
            session,
            thread_id="thread-1",
            org_id="default",
            user_id="user-1",
            current_sequence=4,
            provider=_Provider(),
            settings=_settings(),
        )

    combined = "\n".join(item["content"] for item in context)
    assert "用户喜欢中文说明" in combined
    assert "用户已经确定要做企业 Agent" in combined
    assert "最近问题" in combined
    assert "当前输入" in combined
    assert "很早的长消息" not in combined
    await engine.dispose()


async def test_启发式长期记忆抽取会写入用户记忆() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        await extract_and_store_long_memories(
            session,
            org_id="default",
            user_id="user-1",
            run_id="run-1",
            messages=[{"role": "user", "content": "记住：我喜欢先给结论"}],
            provider=_Provider(),
            settings=_settings(),
        )
        await session.commit()
        memories = list(await session.scalars(select(UserMemory)))

    assert any("我喜欢先给结论" in memory.content for memory in memories)
    await engine.dispose()
