from datetime import UTC, datetime, timedelta

import jwt
import pytest
from fastapi import HTTPException

from tagent_agent_api.auth import require_identity
from tagent_agent_api.config import get_settings


@pytest.mark.asyncio
async def test_内部jwt可解析用户身份() -> None:
    settings = get_settings()
    token = jwt.encode(
        {
            "sub": "user-1",
            "username": "user-1",
            "org_id": "default",
            "role": "user",
            "aud": settings.internal_jwt_audience,
            "iss": settings.internal_jwt_issuer,
            "iat": datetime.now(UTC),
            "exp": datetime.now(UTC) + timedelta(seconds=60),
        },
        settings.internal_jwt_secret,
        algorithm="HS256",
    )
    identity = await require_identity(f"Bearer {token}")
    assert identity.user_id == "user-1"


@pytest.mark.asyncio
async def test_缺少内部jwt时拒绝访问() -> None:
    with pytest.raises(HTTPException) as error:
        await require_identity(None)
    assert error.value.status_code == 401
