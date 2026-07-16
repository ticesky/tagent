from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class WorkerSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "sqlite+aiosqlite:///./tagent-agent.db"
    redis_url: str = "redis://localhost:6379/1"
    celery_broker_url: str = "redis://localhost:6379/0"
    model_provider: str = "mock"
    mock_model_delay_ms: int = 30
    mock_model_fail_after_chunks: int = 0
    mock_model_interrupt_after_chunks: int = 0
    anthropic_base_url: str = "https://api.anthropic.com"
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-sonnet-4-20250514"
    anthropic_timeout_seconds: int = 60
    run_lease_seconds: int = 30
    draft_flush_seconds: float = 1.0
    draft_flush_bytes: int = 2048
    delta_flush_seconds: float = 0.1
    delta_flush_chars: int = 256
    outbox_batch_size: int = 20
    outbox_poll_ms: int = 500
    outbox_max_backoff_seconds: int = 60


@lru_cache
def get_worker_settings() -> WorkerSettings:
    return WorkerSettings()
