from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Agent API 配置；生产环境由容器 Secret 注入敏感值。"""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "sqlite+aiosqlite:///./tagent-agent.db"
    redis_url: str = "redis://localhost:6379/1"
    celery_broker_url: str = "redis://localhost:6379/0"
    internal_jwt_secret: str = Field(min_length=32, default="development-internal-secret-change-me")
    internal_jwt_audience: str = "tagent-agent-api"
    internal_jwt_issuer: str = "tagent-bff"
    run_event_retention_seconds: int = 3600
    sse_heartbeat_seconds: int = 15
    sse_poll_seconds: float = 0.2
    # 本地企业版凭据托管使用应用层加密；生产应由 KMS/Secret Manager 注入高强度随机值。
    credential_encryption_key: str = Field(
        min_length=16, default="development-credential-key-change-me"
    )
    mcp_allow_http: bool = False
    mcp_allow_private_hosts: bool = False

    @property
    def normalized_database_url(self) -> str:
        """兼容旧的 asyncmy 连接串；首轮开发环境允许沿用现有 .env。"""
        return self.database_url.replace("mysql+asyncmy://", "mysql+aiomysql://", 1)


@lru_cache
def get_settings() -> Settings:
    return Settings()
