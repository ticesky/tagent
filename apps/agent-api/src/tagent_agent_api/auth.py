from dataclasses import dataclass

import jwt
from fastapi import Header, HTTPException, status

from .config import get_settings


@dataclass(frozen=True)
class Identity:
    user_id: str
    org_id: str
    role: str


async def require_identity(authorization: str | None = Header(default=None)) -> Identity:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "缺少内部身份凭证")
    token = authorization.removeprefix("Bearer ")
    settings = get_settings()
    try:
        claims = jwt.decode(
            token,
            settings.internal_jwt_secret,
            algorithms=["HS256"],
            audience=settings.internal_jwt_audience,
            issuer=settings.internal_jwt_issuer,
            options={"require": ["exp", "iat", "sub", "aud", "iss"]},
        )
    except jwt.PyJWTError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "内部身份凭证无效") from exc
    if claims.get("role") not in {"admin", "user"}:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "内部身份凭证角色无效")
    if not isinstance(claims.get("username"), str):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "内部身份凭证缺少用户名")
    return Identity(
        user_id=str(claims["sub"]),
        org_id=str(claims.get("org_id", "default")),
        role=str(claims["role"]),
    )
