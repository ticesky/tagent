import importlib
import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import jwt
import pytest_asyncio
from dotenv import load_dotenv
from httpx import ASGITransport, AsyncClient

from tagent_agent_api import config as config_module  # noqa: E402
from tagent_agent_api import database as database_module  # noqa: E402
from tagent_agent_api import main as main_module  # noqa: E402

load_dotenv(override=False)

app = main_module.app


def _activate_integration_runtime() -> None:
    """仅在 integration 运行时切换到真实 MySQL/Redis。"""

    global app
    mysql_user = os.getenv("MYSQL_USER", "tagent")
    mysql_password = os.getenv("MYSQL_PASSWORD", "tagent-dev-password")
    mysql_database = os.getenv("TAGENT_TEST_MYSQL_DATABASE", "agent")
    os.environ["DATABASE_URL"] = os.getenv(
        "TAGENT_TEST_DATABASE_URL",
        f"mysql+asyncmy://{mysql_user}:{mysql_password}@127.0.0.1:3306/{mysql_database}",
    )
    os.environ["REDIS_URL"] = os.getenv("TAGENT_TEST_REDIS_URL", "redis://127.0.0.1:6379/1")
    os.environ["CELERY_BROKER_URL"] = os.getenv(
        "TAGENT_TEST_CELERY_BROKER_URL",
        "redis://127.0.0.1:6379/0",
    )
    os.environ["INTERNAL_JWT_SECRET"] = os.getenv(
        "TAGENT_TEST_INTERNAL_JWT_SECRET",
        "test-internal-secret-at-least-32-bytes",
    )
    config_module.get_settings.cache_clear()
    importlib.reload(database_module)
    importlib.reload(main_module)
    app = main_module.app


def pytest_configure(config) -> None:
    markexpr = getattr(config.option, "markexpr", "") or ""
    if "integration" not in markexpr or "not integration" in markexpr:
        return
    # 只有显式选择 integration 时才接管全局运行时，避免单测被真实容器配置污染。
    _activate_integration_runtime()


def auth_header(user_id: str = "user-1", role: str = "user") -> dict[str, str]:
    now = datetime.now(UTC)
    token = jwt.encode(
        {
            "sub": user_id,
            "username": user_id,
            "role": role,
            "iss": "tagent-bff",
            "aud": "tagent-agent-api",
            "iat": now,
            "exp": now + timedelta(seconds=60),
        },
        os.environ["INTERNAL_JWT_SECRET"],
        algorithm="HS256",
    )
    return {"Authorization": f"Bearer {token}"}


@pytest_asyncio.fixture
async def client() -> AsyncIterator[AsyncClient]:
    if app is None:
        raise RuntimeError("integration runtime not activated")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as value:
        yield value
