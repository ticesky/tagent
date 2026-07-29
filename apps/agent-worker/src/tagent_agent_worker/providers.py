import asyncio
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from typing import Any

from pydantic import SecretStr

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
        tool_result = ""
        if "工具结果：" in content:
            extracted = content.rsplit("工具结果：", 1)[-1].strip()
            tool_result = extracted.splitlines()[0].strip() if extracted else ""
        response = f"这是 Mock Agent 的回复：{tool_result or content}"
        chunks = [response[index : index + 3] for index in range(0, len(response), 3)]
        for index, chunk in enumerate(chunks, start=1):
            if self.settings.mock_model_interrupt_after_chunks == index:
                raise ConnectionError("MOCK_MODEL_INTERRUPTED")
            if self.settings.mock_model_fail_after_chunks == index:
                raise RuntimeError("MOCK_MODEL_FAILURE")
            await asyncio.sleep(self.settings.mock_model_delay_ms / 1000)
            yield chunk


def _load_chat_anthropic() -> Any:
    try:
        from langchain_anthropic import ChatAnthropic
    except ImportError as exc:
        raise RuntimeError("MODEL_PROVIDER_UNAVAILABLE:LANGCHAIN_ANTHROPIC_MISSING") from exc
    return ChatAnthropic


def _build_chat_anthropic(settings: WorkerSettings) -> Any:
    chat_anthropic = _load_chat_anthropic()
    api_key = SecretStr(settings.anthropic_api_key) if settings.anthropic_api_key else None
    base_kwargs: dict[str, Any] = {
        "temperature": 0.0,
        "base_url": settings.anthropic_base_url,
        # LangChain 负责兼容 Anthropic SDK 和兼容网关；这里仍保留超时配置，避免外部调用无限挂起。
        "timeout": settings.anthropic_timeout_seconds,
        "stop": None,
    }
    if api_key is not None:
        base_kwargs["api_key"] = api_key

    # 不同 langchain-anthropic 版本在模型字段上存在 model/model_name 差异；
    # 这里做一次窄范围兼容，避免升级依赖时影响 Run/SSE/租约等平台层协议。
    candidate_kwargs = (
        {"model_name": settings.anthropic_model, **base_kwargs},
        {"model": settings.anthropic_model, **base_kwargs},
        {"model_name": settings.anthropic_model, **{**base_kwargs, "timeout": None}},
        {"model": settings.anthropic_model, **{**base_kwargs, "timeout": None}},
    )
    last_error: TypeError | None = None
    for kwargs in candidate_kwargs:
        try:
            return chat_anthropic(**kwargs)
        except TypeError as exc:
            last_error = exc
    raise RuntimeError("MODEL_PROVIDER_UNAVAILABLE:CHAT_ANTHROPIC_INIT") from last_error


def _normalize_messages(messages: list[Message]) -> list[dict[str, str]]:
    """转成 LangChain 可识别的通用 chat dict，避免 Provider 层依赖具体消息类。"""
    return [
        {"role": item.get("role") or "user", "content": item.get("content") or ""}
        for item in messages
    ]


def _extract_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(_extract_text(item) for item in value)
    if isinstance(value, dict):
        text = value.get("text")
        if isinstance(text, str):
            return text
        return _extract_text(value.get("content") or value.get("delta"))

    text = getattr(value, "text", None)
    if isinstance(text, str):
        return text
    content = getattr(value, "content", None)
    if content is not None and content is not value:
        return _extract_text(content)
    return ""


class AnthropicProvider(ModelProvider):
    def __init__(self, settings: WorkerSettings) -> None:
        self.settings = settings
        self._model = _build_chat_anthropic(settings)

    def capabilities(self) -> dict[str, bool]:
        # LangChain 适配器支持 bind_tools，但本轮平台仍使用自有工具循环驱动执行。
        return {"streaming": True, "tools": True}

    async def stream(
        self, messages: list[Message], config: dict[str, Any] | None = None
    ) -> AsyncIterator[str]:
        if not self.settings.anthropic_api_key:
            raise RuntimeError("MODEL_CREDENTIAL_MISSING")

        max_tokens = int((config or {}).get("max_tokens", 4096))
        # LangChain 只接管厂商协议兼容；流式块仍在 Worker 中转成我们的 SSE、草稿和快照。
        runnable = self._model.bind(max_tokens=max_tokens)
        async for chunk in runnable.astream(_normalize_messages(messages)):
            text = _extract_text(chunk)
            if text:
                yield text


def build_provider(settings: WorkerSettings) -> ModelProvider:
    if settings.model_provider == "mock":
        return MockProvider(settings)
    if settings.model_provider == "anthropic":
        return AnthropicProvider(settings)
    raise ValueError(f"不支持的模型Provider：{settings.model_provider}")
