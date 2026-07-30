import importlib
import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import jwt
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///./tagent-test.db"
os.environ["INTERNAL_JWT_SECRET"] = "test-internal-secret-at-least-32-bytes"

from tagent_agent_api import database  # noqa: E402
from tagent_agent_api.config import get_settings  # noqa: E402

get_settings.cache_clear()
importlib.reload(database)
from tagent_agent_api.main import app  # noqa: E402
from tagent_agent_api.models import Base  # noqa: E402


@pytest_asyncio.fixture(autouse=True)
async def clean_database() -> AsyncIterator[None]:
    async with database.engine.begin() as connection:
        await connection.run_sync(Base.metadata.drop_all)
        await connection.run_sync(Base.metadata.create_all)
    yield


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
        "test-internal-secret-at-least-32-bytes",
        algorithm="HS256",
    )
    return {"Authorization": f"Bearer {token}"}


@pytest_asyncio.fixture
async def client() -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as value:
        yield value
