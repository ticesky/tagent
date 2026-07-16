import asyncio
import json
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from typing import Any

import httpx

from .config import WorkerSettings

Message = dict[str, str]


class ModelProvider(ABC):
    @abstractmethod
    def stream(
        self, messages: list[Message], config: dict[str, Any] | None = None
    ) -> AsyncIterator[str]:
        """按顺序产出文本增量。"""
        raise NotImplementedError

    def count_tokens(self, messages: list[Message]) -> int:
        # 首轮使用稳定的近似计数；接入厂商Tokenizer后可替换而不影响运行契约。
        return sum(max(1, len(item["content"]) // 4) for item in messages)

    async def healthcheck(self) -> bool:
        return True

    def capabilities(self) -> dict[str, bool]:
        return {"streaming": True, "tools": False}


class MockProvider(ModelProvider):
    def __init__(self, settings: WorkerSettings) -> None:
        self.settings = settings

    async def stream(
        self, messages: list[Message], config: dict[str, Any] | None = None
    ) -> AsyncIterator[str]:
        content = messages[-1]["content"] if messages else ""
        response = f"这是 Mock Agent 的回复：{content}"
        chunks = [response[index : index + 3] for index in range(0, len(response), 3)]
        for index, chunk in enumerate(chunks, start=1):
            if self.settings.mock_model_interrupt_after_chunks == index:
                raise ConnectionError("MOCK_MODEL_INTERRUPTED")
            if self.settings.mock_model_fail_after_chunks == index:
                raise RuntimeError("MOCK_MODEL_FAILURE")
            await asyncio.sleep(self.settings.mock_model_delay_ms / 1000)
            yield chunk


class AnthropicProvider(ModelProvider):
    def __init__(self, settings: WorkerSettings) -> None:
        self.settings = settings

    async def stream(
        self, messages: list[Message], config: dict[str, Any] | None = None
    ) -> AsyncIterator[str]:
        if not self.settings.anthropic_api_key:
            raise RuntimeError("MODEL_CREDENTIAL_MISSING")
        url = f"{self.settings.anthropic_base_url.rstrip('/')}/v1/messages"
        headers = {
            "x-api-key": self.settings.anthropic_api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        body: dict[str, Any] = {
            "model": self.settings.anthropic_model,
            "max_tokens": int((config or {}).get("max_tokens", 4096)),
            "stream": True,
            "messages": messages,
        }
        timeout = httpx.Timeout(self.settings.anthropic_timeout_seconds)
        async with httpx.AsyncClient(timeout=timeout) as client:
            async with client.stream("POST", url, headers=headers, json=body) as response:
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if not line.startswith("data: ") or line == "data: [DONE]":
                        continue
                    event = json.loads(line.removeprefix("data: "))
                    if event.get("type") == "content_block_delta":
                        text = event.get("delta", {}).get("text")
                        if text:
                            yield str(text)


def build_provider(settings: WorkerSettings) -> ModelProvider:
    if settings.model_provider == "mock":
        return MockProvider(settings)
    if settings.model_provider == "anthropic":
        return AnthropicProvider(settings)
    raise ValueError(f"不支持的模型Provider：{settings.model_provider}")
