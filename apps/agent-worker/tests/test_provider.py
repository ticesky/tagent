import pytest

from tagent_agent_worker.config import WorkerSettings
from tagent_agent_worker.providers import MockProvider


@pytest.mark.asyncio
async def test_mock模型确定性流式输出() -> None:
    provider = MockProvider(WorkerSettings(mock_model_delay_ms=0))
    parts = [part async for part in provider.stream([{"role": "user", "content": "你好"}])]
    assert "".join(parts) == "这是 Mock Agent 的回复：你好"


@pytest.mark.asyncio
async def test_mock模型可模拟中断() -> None:
    provider = MockProvider(
        WorkerSettings(mock_model_delay_ms=0, mock_model_interrupt_after_chunks=2)
    )
    with pytest.raises(ConnectionError, match="MOCK_MODEL_INTERRUPTED"):
        _ = [part async for part in provider.stream([{"role": "user", "content": "你好"}])]
