import pytest

from tagent_agent_worker.config import WorkerSettings


def test_worker配置兼容通用模型变量(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in [
        "MODEL_PROVIDER",
        "AGENT_PROVIDER",
        "ANTHROPIC_BASE_URL",
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_MODEL",
        "MODEL",
    ]:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AGENT_MODEL", "anthropic:Claude Sonnet 4.6")
    monkeypatch.setenv("BASE_URL", "https://example.com")
    monkeypatch.setenv("API_KEY", "sk-test")

    settings = WorkerSettings(_env_file=None)

    assert settings.model_provider == "anthropic"
    assert settings.anthropic_model == "Claude Sonnet 4.6"
    assert settings.anthropic_base_url == "https://example.com"
    assert settings.anthropic_api_key == "sk-test"
