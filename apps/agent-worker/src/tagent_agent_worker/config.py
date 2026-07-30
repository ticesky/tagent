from functools import lru_cache

from pydantic import AliasChoices, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class WorkerSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "sqlite+aiosqlite:///./tagent-agent.db"
    redis_url: str = "redis://localhost:6379/1"
    celery_broker_url: str = "redis://localhost:6379/0"
    # 兼容旧环境里直接写 AGENT_MODEL=anthropic:xxx 的方式，同时保留显式 MODEL_PROVIDER。
    model_provider: str = Field(
        default="mock",
        validation_alias=AliasChoices("MODEL_PROVIDER", "AGENT_PROVIDER"),
    )
    agent_model: str | None = Field(default=None, validation_alias="AGENT_MODEL", exclude=True)
    mock_model_delay_ms: int = 30
    mock_model_fail_after_chunks: int = 0
    mock_model_interrupt_after_chunks: int = 0
    # 支持 Anthropic 专用变量，也兼容用户习惯的 BASE_URL / API_KEY 简写。
    anthropic_base_url: str = Field(
        default="https://api.anthropic.com",
        validation_alias=AliasChoices("ANTHROPIC_BASE_URL", "BASE_URL"),
    )
    anthropic_api_key: str = Field(
        default="",
        validation_alias=AliasChoices("ANTHROPIC_API_KEY", "API_KEY"),
    )
    anthropic_model: str = Field(
        default="claude-sonnet-4-20250514",
        validation_alias=AliasChoices("ANTHROPIC_MODEL", "MODEL"),
    )
    anthropic_timeout_seconds: int = 60
    run_lease_seconds: int = 30
    draft_flush_seconds: float = 1.0
    draft_flush_bytes: int = 2048
    delta_flush_seconds: float = 0.1
    delta_flush_chars: int = 256
    outbox_batch_size: int = 20
    outbox_poll_ms: int = 500
    outbox_max_backoff_seconds: int = 60
    tool_execution_enabled: bool = True
    tool_timeout_seconds: float = 10.0
    tool_require_approval: bool = False
    mcp_enabled: bool = True
    mcp_servers_json: str = "[]"
    mcp_database_enabled: bool = True
    mcp_allow_http: bool = False
    mcp_allow_private_hosts: bool = False
    mcp_pool_max_connections: int = 4
    mcp_pool_idle_seconds: int = 60
    mcp_tool_cache_ttl_seconds: int = 60
    mcp_circuit_breaker_failures: int = 3
    mcp_circuit_breaker_seconds: int = 30
    credential_encryption_key: str = Field(
        min_length=16, default="development-credential-key-change-me"
    )
    skill_enabled: bool = True
    skill_root_dir: str = "skills"
    skill_max_matches: int = 5
    skill_max_content_chars: int = 8000
    memory_enabled: bool = True
    long_memory_enabled: bool = True
    memory_max_items: int = 20
    context_max_tokens: int = 12000
    context_recent_messages: int = 12
    summary_trigger_tokens: int = 6000
    summary_target_tokens: int = 1200
    history_retrieval_enabled: bool = True
    history_retrieval_scope: str = "thread"
    history_retrieval_max_results: int = 5
    history_retrieval_max_snippet_chars: int = 800
    history_retrieval_min_score: int = 20
    history_retrieval_cross_thread_enabled: bool = False

    @model_validator(mode="after")
    def _apply_agent_model_alias(self) -> "WorkerSettings":
        # 允许用 AGENT_MODEL 一条变量同时描述供应商和模型名。
        if self.agent_model:
            provider, separator, model = self.agent_model.partition(":")
            if provider.strip():
                self.model_provider = provider.strip()
            if separator and model.strip():
                self.anthropic_model = model.strip()
            elif self.agent_model.strip():
                self.anthropic_model = self.agent_model.strip()
        return self


@lru_cache
def get_worker_settings() -> WorkerSettings:
    return WorkerSettings()
