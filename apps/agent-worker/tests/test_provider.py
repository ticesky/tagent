import pytest

from tagent_agent_worker.config import WorkerSettings
from tagent_agent_worker.providers import AnthropicProvider, MockProvider


@pytest.mark.asyncio
async def test_mock模型确定性流式输出() -> None:
    provider = MockProvider(WorkerSettings(mock_model_delay_ms=0))
    parts = [part async for part in provider.stream([{"role": "user", "content": "你好"}])]
    assert "".join(parts) == "这是 Mock Agent 的回复：你好"


@pytest.mark.asyncio
async def test_mock模型可读取工具结果上下文() -> None:
    provider = MockProvider(WorkerSettings(mock_model_delay_ms=0))
    parts = [
        part
        async for part in provider.stream(
            [{"role": "user", "content": "工具名称：calculator\n工具结果：3"}]
        )
    ]
    assert "".join(parts) == "这是 Mock Agent 的回复：3"


@pytest.mark.asyncio
async def test_mock模型可模拟中断() -> None:
    provider = MockProvider(
        WorkerSettings(mock_model_delay_ms=0, mock_model_interrupt_after_chunks=2)
    )
    with pytest.raises(ConnectionError, match="MOCK_MODEL_INTERRUPTED"):
        _ = [part async for part in provider.stream([{"role": "user", "content": "你好"}])]


class _FakeChunk:
    def __init__(self, content: object) -> None:
        self.content = content


class _FakeRunnable:
    def __init__(self, **kwargs: object) -> None:
        self.init_kwargs = kwargs
        self.bound_kwargs: dict[str, object] = {}
        self.seen_messages: list[dict[str, str]] = []

    def bind(self, **kwargs: object) -> "_FakeRunnable":
        self.bound_kwargs = kwargs
        return self

    async def astream(self, messages: list[dict[str, str]]) -> object:
        self.seen_messages = messages
        yield _FakeChunk("你")
        yield _FakeChunk([{"type": "text", "text": "好"}])
        yield _FakeChunk({"delta": {"text": "呀"}})


@pytest.mark.asyncio
async def test_anthropic_provider_使用_langchain_chunk_适配(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import tagent_agent_worker.providers as providers

    monkeypatch.setattr(providers, "_load_chat_anthropic", lambda: _FakeRunnable)
    provider = AnthropicProvider(
        WorkerSettings(
            model_provider="anthropic",
            anthropic_api_key="sk-test",
            anthropic_base_url="https://example.com",
            anthropic_model="claude-sonnet",
        )
    )
    parts = [
        part
        async for part in provider.stream(
            [{"role": "user", "content": "你好"}], {"max_tokens": 128}
        )
    ]

    assert "".join(parts) == "你好呀"
    assert provider._model.bound_kwargs == {"max_tokens": 128}
    assert provider._model.seen_messages == [{"role": "user", "content": "你好"}]
