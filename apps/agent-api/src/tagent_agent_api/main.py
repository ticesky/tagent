import asyncio
import hashlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from redis.asyncio import Redis
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from uuid6 import uuid7

from .auth import Identity, require_identity
from .config import get_settings
from .database import create_schema, get_session, session_factory
from .dlp import inspect_egress
from .events import append_event, read_stream_events
from .mcp_probe import McpProbeError, probe_streamable_http_tools
from .mcp_security import McpSecurityError, validate_mcp_http_url
from .models import (
    HistoryRetrievalEvent,
    McpAuditEvent,
    McpCredential,
    McpServer,
    McpToolCache,
    MemoryAuditEvent,
    Message,
    OutboxEvent,
    Run,
    RunEvent,
    SkillPackage,
    Thread,
    UserMemory,
    now_utc,
)
from .schemas import (
    CreateMcpServerRequest,
    CreateMemoryRequest,
    CreateRunRequest,
    CreateSkillRequest,
    CreateThreadRequest,
    HistoryRetrievalHitResponse,
    HistoryRetrievalResponse,
    McpServerResponse,
    McpServerTestResponse,
    McpToolResponse,
    MemoryResponse,
    MessageResponse,
    RunResponse,
    SkillResponse,
    SkillValidationResponse,
    ThreadResponse,
    UpdateMcpServerRequest,
    UpdateMemoryRequest,
    UpdateSkillRequest,
)
from .secrets import decrypt_secret, encrypt_secret, secret_hash

settings = get_settings()
redis_client = Redis.from_url(settings.redis_url, decode_responses=True)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    await create_schema()
    yield
    await redis_client.aclose()


app = FastAPI(title="Tagent Agent API", version="0.1.0", lifespan=lifespan)


def thread_dto(item: Thread) -> ThreadResponse:
    return ThreadResponse.model_validate(item, from_attributes=True)


def message_dto(item: Message) -> MessageResponse:
    return MessageResponse.model_validate(item, from_attributes=True)


def run_dto(item: Run) -> RunResponse:
    return RunResponse.model_validate(item, from_attributes=True)


def require_admin(identity: Identity) -> None:
    if identity.role != "admin":
        # 管理能力只暴露给 admin；BFF 已认证，Python 仍必须基于内部 JWT 再校验角色。
        raise HTTPException(status.HTTP_403_FORBIDDEN, "需要管理员权限")


def memory_dto(item: UserMemory) -> MemoryResponse:
    return MemoryResponse.model_validate(item, from_attributes=True)


def history_retrieval_hit_dto(payload: dict[str, Any]) -> HistoryRetrievalHitResponse:
    return HistoryRetrievalHitResponse(
        message_id=str(payload.get("message_id") or ""),
        thread_id=str(payload.get("thread_id") or ""),
        run_id=str(payload.get("run_id") or ""),
        sequence=int(payload.get("sequence") or 0),
        role=str(payload.get("role") or "user"),
        source_type=str(payload.get("source_type") or "reference"),
        score=int(payload.get("score") or 0),
        snippet=str(payload.get("snippet") or ""),
        content_hash=str(payload.get("content_hash") or ""),
        filter_reasons=[str(value) for value in payload.get("filter_reasons") or []],
        selected=bool(payload.get("selected")),
    )


def history_retrieval_dto(item: HistoryRetrievalEvent) -> HistoryRetrievalResponse:
    payload = item.payload if isinstance(item.payload, dict) else {}
    return HistoryRetrievalResponse(
        id=item.id,
        run_id=item.run_id,
        thread_id=item.thread_id,
        query_hash=item.query_hash,
        query_preview=item.query_preview,
        trigger_reason=item.trigger_reason,
        candidate_count=item.candidate_count,
        injected_count=item.injected_count,
        hits=[
            history_retrieval_hit_dto(payload_item)
            for payload_item in payload.get("hits") or []
            if isinstance(payload_item, dict)
        ],
        created_at=item.created_at,
    )


def skill_dto(item: SkillPackage) -> SkillResponse:
    content = item.content_blob.decode("utf-8", errors="replace")
    return SkillResponse(
        id=item.id,
        scope=item.scope,
        org_id=item.org_id,
        user_id=item.user_id,
        skill_key=item.skill_key,
        version=item.version,
        name=item.name,
        description=item.description,
        status=item.status,
        trigger_keywords=[str(value) for value in item.trigger_keywords or []],
        always_on=item.always_on,
        content=content,
        content_sha256=item.content_sha256,
        created_at=item.created_at,
        updated_at=item.updated_at,
    )


async def mcp_server_dto(session: AsyncSession, item: McpServer) -> McpServerResponse:
    credentials = list(
        await session.scalars(select(McpCredential).where(McpCredential.server_id == item.id))
    )
    return McpServerResponse(
        id=item.id,
        name=item.name,
        transport=item.transport,
        command=item.command,
        args=[str(value) for value in item.args or []],
        cwd=item.cwd,
        env={str(key): str(value) for key, value in (item.env or {}).items()},
        inherit_env=item.inherit_env,
        url=item.url,
        headers={str(key): str(value) for key, value in (item.headers or {}).items()},
        credential_header_names=sorted(
            credential.key_name for credential in credentials if credential.location == "header"
        ),
        credential_env_names=sorted(
            credential.key_name for credential in credentials if credential.location == "env"
        ),
        risk_level=item.risk_level,
        status=item.status,
        allow_http=item.allow_http,
        allow_private_hosts=item.allow_private_hosts,
        allowed_hosts=[str(value) for value in item.allowed_hosts or []],
        created_at=item.created_at,
        updated_at=item.updated_at,
    )


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _validate_memory_content(content: str) -> str | None:
    violation = inspect_egress(content)
    return violation.rule_id if violation else None


def _validate_skill_payload(
    *,
    scope: str,
    skill_key: str,
    content: str,
    trigger_keywords: list[str],
) -> list[str]:
    errors: list[str] = []
    if scope not in {"system", "org", "user"}:
        errors.append("scope 必须是 system、org 或 user")
    if not skill_key:
        errors.append("skill_key 不能为空")
    if len(content.encode()) > 1024 * 1024:
        errors.append("Skill 内容不能超过 1MB")
    if len(trigger_keywords) > 50:
        errors.append("触发词不能超过 50 个")
    violation = inspect_egress(content)
    if violation is not None:
        errors.append(f"Skill 内容触发 DLP：{violation.rule_id}")
    return errors


def _validate_mcp_server_shape(body: CreateMcpServerRequest | UpdateMcpServerRequest) -> None:
    transport = getattr(body, "transport", None)
    url = getattr(body, "url", None)
    command = getattr(body, "command", None)
    if transport == "stdio" and not command:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "stdio MCP 缺少 command")
    if transport == "streamable_http" and not url:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "streamable_http MCP 缺少 url")


def _validate_mcp_url_or_400(item: McpServer) -> None:
    if item.transport != "streamable_http" or not item.url:
        return
    try:
        validate_mcp_http_url(
            item.url,
            allow_http=settings.mcp_allow_http or item.allow_http,
            allow_private_hosts=settings.mcp_allow_private_hosts or item.allow_private_hosts,
            allowed_hosts=item.allowed_hosts,
            resolve_dns=False,
        )
    except McpSecurityError as exc:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            detail={"code": exc.code, "message": exc.message},
        ) from exc


async def _replace_credentials(
    session: AsyncSession,
    server_id: str,
    *,
    location: str,
    values: dict[str, str] | None,
) -> None:
    if values is None:
        return
    for key, value in values.items():
        existing = await session.scalar(
            select(McpCredential).where(
                McpCredential.server_id == server_id,
                McpCredential.location == location,
                McpCredential.key_name == key,
            )
        )
        encrypted = encrypt_secret(value, settings.credential_encryption_key)
        if existing:
            existing.encrypted_value = encrypted
            existing.value_hash = secret_hash(value)
            existing.updated_at = now_utc()
        else:
            session.add(
                McpCredential(
                    id=str(uuid7()),
                    server_id=server_id,
                    location=location,
                    key_name=key,
                    encrypted_value=encrypted,
                    value_hash=secret_hash(value),
                )
            )


async def owned_thread(
    session: AsyncSession, thread_id: str, identity: Identity, *, lock: bool = False
) -> Thread:
    statement = select(Thread).where(
        Thread.id == thread_id, Thread.user_id == identity.user_id, Thread.org_id == identity.org_id
    )
    if lock:
        statement = statement.with_for_update()
    item = await session.scalar(statement)
    if item is None:
        # 所有权错误与不存在统一返回404，避免泄漏其他用户资源是否存在。
        raise HTTPException(status.HTTP_404_NOT_FOUND, "会话不存在")
    return item


async def owned_run(
    session: AsyncSession, run_id: str, identity: Identity, *, lock: bool = False
) -> Run:
    # Run 不直接保存 org_id，所以必须回连 Thread 同时校验组织与会话所有者，
    # 避免历史召回、SSE、取消等 Run 级接口在异常数据下跨组织或跨用户读取。
    statement = select(Run).join(Thread, Run.thread_id == Thread.id).where(
        Run.id == run_id,
        Run.user_id == identity.user_id,
        Thread.org_id == identity.org_id,
        Thread.user_id == identity.user_id,
    )
    if lock:
        statement = statement.with_for_update()
    item = await session.scalar(statement)
    if item is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "运行不存在")
    return item


@app.get("/health")
async def health() -> dict[str, str]:
    try:
        async with session_factory() as session:
            await session.execute(select(1))
        await redis_client.ping()
    except Exception as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "依赖服务尚未就绪") from exc
    return {"status": "ok"}


@app.post("/api/v1/threads", response_model=ThreadResponse, status_code=201)
async def create_thread(
    body: CreateThreadRequest,
    identity: Identity = Depends(require_identity),
    session: AsyncSession = Depends(get_session),
) -> ThreadResponse:
    item = Thread(
        id=str(uuid7()), org_id=identity.org_id, user_id=identity.user_id, title=body.title
    )
    session.add(item)
    await session.commit()
    return thread_dto(item)


@app.get("/api/v1/threads", response_model=list[ThreadResponse])
async def list_threads(
    identity: Identity = Depends(require_identity),
    session: AsyncSession = Depends(get_session),
) -> list[ThreadResponse]:
    rows = await session.scalars(
        select(Thread)
        .where(Thread.user_id == identity.user_id, Thread.org_id == identity.org_id)
        .order_by(Thread.updated_at.desc())
    )
    return [thread_dto(item) for item in rows]


@app.get("/api/v1/threads/{thread_id}/messages", response_model=list[MessageResponse])
async def list_messages(
    thread_id: str,
    identity: Identity = Depends(require_identity),
    session: AsyncSession = Depends(get_session),
) -> list[MessageResponse]:
    await owned_thread(session, thread_id, identity)
    rows = await session.scalars(
        select(Message).where(Message.thread_id == thread_id).order_by(Message.sequence)
    )
    return [message_dto(item) for item in rows]


@app.get("/api/v1/memories", response_model=list[MemoryResponse])
async def list_memories(
    identity: Identity = Depends(require_identity),
    session: AsyncSession = Depends(get_session),
) -> list[MemoryResponse]:
    rows = await session.scalars(
        select(UserMemory)
        .where(
            UserMemory.org_id == identity.org_id,
            UserMemory.user_id == identity.user_id,
            UserMemory.status != "deleted",
        )
        .order_by(UserMemory.updated_at.desc())
    )
    return [memory_dto(item) for item in rows]


@app.get("/api/v1/runs/{run_id}/history-retrievals", response_model=list[HistoryRetrievalResponse])
async def list_history_retrievals(
    run_id: str,
    identity: Identity = Depends(require_identity),
    session: AsyncSession = Depends(get_session),
) -> list[HistoryRetrievalResponse]:
    await owned_run(session, run_id, identity)
    rows = await session.scalars(
        select(HistoryRetrievalEvent)
        .where(HistoryRetrievalEvent.run_id == run_id)
        .order_by(HistoryRetrievalEvent.created_at.asc())
    )
    return [history_retrieval_dto(item) for item in rows]


@app.post("/api/v1/memories", response_model=MemoryResponse, status_code=201)
async def create_memory(
    body: CreateMemoryRequest,
    identity: Identity = Depends(require_identity),
    session: AsyncSession = Depends(get_session),
) -> MemoryResponse:
    violation_rule = _validate_memory_content(body.content)
    content_hash = _sha256_text(body.content)
    if violation_rule:
        session.add(
            MemoryAuditEvent(
                id=str(uuid7()),
                org_id=identity.org_id,
                user_id=identity.user_id,
                event_type="user_create",
                result="dlp_blocked",
                reason=violation_rule,
                content_hash=content_hash,
            )
        )
        await session.commit()
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            detail={"code": "MEMORY_DLP_BLOCKED", "rule_id": violation_rule},
        )
    item = UserMemory(
        id=str(uuid7()),
        org_id=identity.org_id,
        user_id=identity.user_id,
        content=body.content,
        memory_type=body.memory_type,
        confidence=100,
        content_hash=content_hash,
    )
    session.add(item)
    session.add(
        MemoryAuditEvent(
            id=str(uuid7()),
            org_id=identity.org_id,
            user_id=identity.user_id,
            memory_id=item.id,
            event_type="user_create",
            content_hash=content_hash,
        )
    )
    await session.commit()
    return memory_dto(item)


@app.patch("/api/v1/memories/{memory_id}", response_model=MemoryResponse)
async def update_memory(
    memory_id: str,
    body: UpdateMemoryRequest,
    identity: Identity = Depends(require_identity),
    session: AsyncSession = Depends(get_session),
) -> MemoryResponse:
    item = await session.scalar(
        select(UserMemory).where(
            UserMemory.id == memory_id,
            UserMemory.org_id == identity.org_id,
            UserMemory.user_id == identity.user_id,
            UserMemory.status != "deleted",
        )
    )
    if item is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "记忆不存在")
    if body.content is not None:
        violation_rule = _validate_memory_content(body.content)
        if violation_rule:
            content_hash = _sha256_text(body.content)
            session.add(
                MemoryAuditEvent(
                    id=str(uuid7()),
                    org_id=identity.org_id,
                    user_id=identity.user_id,
                    memory_id=item.id,
                    event_type="user_update",
                    result="dlp_blocked",
                    reason=violation_rule,
                    content_hash=content_hash,
                )
            )
            await session.commit()
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                detail={"code": "MEMORY_DLP_BLOCKED", "rule_id": violation_rule},
            )
        item.content = body.content
        item.content_hash = _sha256_text(body.content)
        item.confidence = 100
    if body.memory_type is not None:
        item.memory_type = body.memory_type
    if body.status is not None:
        item.status = body.status
    item.updated_at = now_utc()
    session.add(
        MemoryAuditEvent(
            id=str(uuid7()),
            org_id=identity.org_id,
            user_id=identity.user_id,
            memory_id=item.id,
            event_type="user_update",
            content_hash=item.content_hash,
        )
    )
    await session.commit()
    return memory_dto(item)


@app.delete("/api/v1/memories/{memory_id}", status_code=204)
async def delete_memory(
    memory_id: str,
    identity: Identity = Depends(require_identity),
    session: AsyncSession = Depends(get_session),
) -> None:
    item = await session.scalar(
        select(UserMemory).where(
            UserMemory.id == memory_id,
            UserMemory.org_id == identity.org_id,
            UserMemory.user_id == identity.user_id,
            UserMemory.status != "deleted",
        )
    )
    if item is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "记忆不存在")
    item.status = "deleted"
    item.updated_at = now_utc()
    session.add(
        MemoryAuditEvent(
            id=str(uuid7()),
            org_id=identity.org_id,
            user_id=identity.user_id,
            memory_id=item.id,
            event_type="user_delete",
            content_hash=item.content_hash,
        )
    )
    await session.commit()


@app.get("/api/v1/skills", response_model=list[SkillResponse])
async def list_skills(
    identity: Identity = Depends(require_identity),
    session: AsyncSession = Depends(get_session),
) -> list[SkillResponse]:
    if identity.role == "admin":
        statement = select(SkillPackage).where(
            (
                (SkillPackage.scope == "system")
                | ((SkillPackage.scope == "org") & (SkillPackage.org_id == identity.org_id))
                | ((SkillPackage.scope == "user") & (SkillPackage.user_id == identity.user_id))
            ),
            SkillPackage.status != "deleted",
        )
    else:
        statement = select(SkillPackage).where(
            SkillPackage.scope == "user",
            SkillPackage.user_id == identity.user_id,
            SkillPackage.status != "deleted",
        )
    rows = await session.scalars(statement.order_by(SkillPackage.updated_at.desc()))
    return [skill_dto(item) for item in rows]


@app.post("/api/v1/skills", response_model=SkillResponse, status_code=201)
async def create_skill(
    body: CreateSkillRequest,
    identity: Identity = Depends(require_identity),
    session: AsyncSession = Depends(get_session),
) -> SkillResponse:
    if body.scope in {"system", "org"}:
        require_admin(identity)
    errors = _validate_skill_payload(
        scope=body.scope,
        skill_key=body.skill_key,
        content=body.content,
        trigger_keywords=body.trigger_keywords,
    )
    if errors:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            detail={"code": "SKILL_INVALID", "errors": errors},
        )
    content_bytes = body.content.encode()
    item = SkillPackage(
        id=str(uuid7()),
        scope=body.scope,
        org_id=identity.org_id if body.scope == "org" else None,
        user_id=identity.user_id if body.scope == "user" else None,
        skill_key=body.skill_key,
        version=body.version,
        name=body.name,
        description=body.description,
        status=body.status,
        trigger_keywords=body.trigger_keywords,
        always_on=body.always_on,
        content_blob=content_bytes,
        content_sha256=_sha256_text(body.content),
        created_by=identity.user_id,
    )
    session.add(item)
    try:
        await session.commit()
    except IntegrityError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, "Skill 版本已存在") from exc
    return skill_dto(item)


async def owned_skill(session: AsyncSession, skill_id: str, identity: Identity) -> SkillPackage:
    item = await session.get(SkillPackage, skill_id)
    if item is None or item.status == "deleted":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Skill 不存在")
    if item.scope in {"system", "org"}:
        require_admin(identity)
        if item.scope == "org" and item.org_id != identity.org_id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Skill 不存在")
    elif item.user_id != identity.user_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Skill 不存在")
    return item


@app.get("/api/v1/skills/{skill_id}", response_model=SkillResponse)
async def get_skill(
    skill_id: str,
    identity: Identity = Depends(require_identity),
    session: AsyncSession = Depends(get_session),
) -> SkillResponse:
    return skill_dto(await owned_skill(session, skill_id, identity))


@app.patch("/api/v1/skills/{skill_id}", response_model=SkillResponse)
async def update_skill(
    skill_id: str,
    body: UpdateSkillRequest,
    identity: Identity = Depends(require_identity),
    session: AsyncSession = Depends(get_session),
) -> SkillResponse:
    item = await owned_skill(session, skill_id, identity)
    next_content = (
        body.content
        if body.content is not None
        else item.content_blob.decode("utf-8", errors="replace")
    )
    next_triggers = (
        body.trigger_keywords if body.trigger_keywords is not None else item.trigger_keywords
    )
    errors = _validate_skill_payload(
        scope=item.scope,
        skill_key=item.skill_key,
        content=next_content,
        trigger_keywords=[str(value) for value in next_triggers or []],
    )
    if errors:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            detail={"code": "SKILL_INVALID", "errors": errors},
        )
    if body.name is not None:
        item.name = body.name
    if body.description is not None:
        item.description = body.description
    if body.trigger_keywords is not None:
        item.trigger_keywords = body.trigger_keywords
    if body.always_on is not None:
        item.always_on = body.always_on
    if body.content is not None:
        item.content_blob = body.content.encode()
        item.content_sha256 = _sha256_text(body.content)
    if body.status is not None:
        item.status = body.status
    item.updated_at = now_utc()
    await session.commit()
    return skill_dto(item)


@app.delete("/api/v1/skills/{skill_id}", status_code=204)
async def delete_skill(
    skill_id: str,
    identity: Identity = Depends(require_identity),
    session: AsyncSession = Depends(get_session),
) -> None:
    item = await owned_skill(session, skill_id, identity)
    item.status = "deleted"
    item.updated_at = now_utc()
    await session.commit()


@app.post("/api/v1/skills/{skill_id}/validate", response_model=SkillValidationResponse)
async def validate_skill(
    skill_id: str,
    identity: Identity = Depends(require_identity),
    session: AsyncSession = Depends(get_session),
) -> SkillValidationResponse:
    item = await owned_skill(session, skill_id, identity)
    errors = _validate_skill_payload(
        scope=item.scope,
        skill_key=item.skill_key,
        content=item.content_blob.decode("utf-8", errors="replace"),
        trigger_keywords=[str(value) for value in item.trigger_keywords or []],
    )
    return SkillValidationResponse(ok=not errors, errors=errors)


@app.post("/api/v1/skills/{skill_id}/enable", response_model=SkillResponse)
async def enable_skill(
    skill_id: str,
    identity: Identity = Depends(require_identity),
    session: AsyncSession = Depends(get_session),
) -> SkillResponse:
    item = await owned_skill(session, skill_id, identity)
    item.status = "active"
    item.updated_at = now_utc()
    await session.commit()
    return skill_dto(item)


@app.post("/api/v1/skills/{skill_id}/disable", response_model=SkillResponse)
async def disable_skill(
    skill_id: str,
    identity: Identity = Depends(require_identity),
    session: AsyncSession = Depends(get_session),
) -> SkillResponse:
    item = await owned_skill(session, skill_id, identity)
    item.status = "disabled"
    item.updated_at = now_utc()
    await session.commit()
    return skill_dto(item)


@app.get("/api/v1/admin/mcp/servers", response_model=list[McpServerResponse])
async def list_mcp_servers(
    identity: Identity = Depends(require_identity),
    session: AsyncSession = Depends(get_session),
) -> list[McpServerResponse]:
    require_admin(identity)
    rows = list(
        await session.scalars(
            select(McpServer)
            .where(McpServer.org_id == identity.org_id, McpServer.status != "deleted")
            .order_by(McpServer.updated_at.desc())
        )
    )
    return [await mcp_server_dto(session, item) for item in rows]


@app.post("/api/v1/admin/mcp/servers", response_model=McpServerResponse, status_code=201)
async def create_mcp_server(
    body: CreateMcpServerRequest,
    identity: Identity = Depends(require_identity),
    session: AsyncSession = Depends(get_session),
) -> McpServerResponse:
    require_admin(identity)
    _validate_mcp_server_shape(body)
    item = McpServer(
        id=str(uuid7()),
        org_id=identity.org_id,
        name=body.name,
        transport=body.transport,
        command=body.command,
        args=body.args,
        cwd=body.cwd,
        env=body.env,
        inherit_env=body.inherit_env,
        url=body.url,
        headers=body.headers,
        risk_level=body.risk_level,
        status=body.status,
        allow_http=body.allow_http,
        allow_private_hosts=body.allow_private_hosts,
        allowed_hosts=body.allowed_hosts,
        created_by=identity.user_id,
    )
    _validate_mcp_url_or_400(item)
    session.add(item)
    await session.flush()
    await _replace_credentials(session, item.id, location="header", values=body.credential_headers)
    await _replace_credentials(session, item.id, location="env", values=body.credential_env)
    session.add(
        McpAuditEvent(
            id=str(uuid7()),
            org_id=identity.org_id,
            server_id=item.id,
            user_id=identity.user_id,
            event_type="create",
        )
    )
    try:
        await session.commit()
    except IntegrityError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, "MCP Server 名称已存在") from exc
    return await mcp_server_dto(session, item)


async def owned_mcp_server(session: AsyncSession, server_id: str, identity: Identity) -> McpServer:
    require_admin(identity)
    item = await session.scalar(
        select(McpServer).where(
            McpServer.id == server_id,
            McpServer.org_id == identity.org_id,
            McpServer.status != "deleted",
        )
    )
    if item is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "MCP Server 不存在")
    return item


@app.patch("/api/v1/admin/mcp/servers/{server_id}", response_model=McpServerResponse)
async def update_mcp_server(
    server_id: str,
    body: UpdateMcpServerRequest,
    identity: Identity = Depends(require_identity),
    session: AsyncSession = Depends(get_session),
) -> McpServerResponse:
    item = await owned_mcp_server(session, server_id, identity)
    if body.command is not None:
        item.command = body.command
    if body.args is not None:
        item.args = body.args
    if body.cwd is not None:
        item.cwd = body.cwd
    if body.env is not None:
        item.env = body.env
    if body.inherit_env is not None:
        item.inherit_env = body.inherit_env
    if body.url is not None:
        item.url = body.url
    if body.headers is not None:
        item.headers = body.headers
    if body.risk_level is not None:
        item.risk_level = body.risk_level
    if body.status is not None:
        item.status = body.status
    if body.allow_http is not None:
        item.allow_http = body.allow_http
    if body.allow_private_hosts is not None:
        item.allow_private_hosts = body.allow_private_hosts
    if body.allowed_hosts is not None:
        item.allowed_hosts = body.allowed_hosts
    _validate_mcp_url_or_400(item)
    await _replace_credentials(session, item.id, location="header", values=body.credential_headers)
    await _replace_credentials(session, item.id, location="env", values=body.credential_env)
    item.updated_at = now_utc()
    session.add(
        McpAuditEvent(
            id=str(uuid7()),
            org_id=identity.org_id,
            server_id=item.id,
            user_id=identity.user_id,
            event_type="update",
        )
    )
    await session.commit()
    return await mcp_server_dto(session, item)


@app.delete("/api/v1/admin/mcp/servers/{server_id}", status_code=204)
async def delete_mcp_server(
    server_id: str,
    identity: Identity = Depends(require_identity),
    session: AsyncSession = Depends(get_session),
) -> None:
    item = await owned_mcp_server(session, server_id, identity)
    item.status = "deleted"
    item.updated_at = now_utc()
    session.add(
        McpAuditEvent(
            id=str(uuid7()),
            org_id=identity.org_id,
            server_id=item.id,
            user_id=identity.user_id,
            event_type="delete",
        )
    )
    await session.commit()


@app.post("/api/v1/admin/mcp/servers/{server_id}/test", response_model=McpServerTestResponse)
async def test_mcp_server(
    server_id: str,
    identity: Identity = Depends(require_identity),
    session: AsyncSession = Depends(get_session),
) -> McpServerTestResponse:
    item = await owned_mcp_server(session, server_id, identity)
    try:
        _validate_mcp_url_or_400(item)
    except HTTPException as exc:
        session.add(
            McpAuditEvent(
                id=str(uuid7()),
                org_id=identity.org_id,
                server_id=item.id,
                user_id=identity.user_id,
                event_type="test",
                result="blocked",
                reason=str(exc.detail),
            )
        )
        await session.commit()
        return McpServerTestResponse(
            ok=False,
            error_code="MCP_SECURITY_BLOCKED",
            message="MCP 安全校验失败",
        )
    tools: list[McpToolResponse] = []
    if item.transport == "streamable_http" and item.url:
        credentials = list(
            await session.scalars(select(McpCredential).where(McpCredential.server_id == item.id))
        )
        headers = {str(key): str(value) for key, value in (item.headers or {}).items()}
        for credential in credentials:
            if credential.location == "header":
                headers[credential.key_name] = decrypt_secret(
                    credential.encrypted_value,
                    settings.credential_encryption_key,
                )
        try:
            discovered = await asyncio.to_thread(
                probe_streamable_http_tools,
                item.url,
                headers=headers,
                timeout_seconds=10,
            )
        except McpProbeError as exc:
            session.add(
                McpAuditEvent(
                    id=str(uuid7()),
                    org_id=identity.org_id,
                    server_id=item.id,
                    user_id=identity.user_id,
                    event_type="test",
                    result="failed",
                    reason=exc.code,
                )
            )
            await session.commit()
            return McpServerTestResponse(ok=False, error_code=exc.code, message=exc.message)
        await session.execute(delete(McpToolCache).where(McpToolCache.server_id == item.id))
        for tool in discovered:
            raw_schema = tool.get("inputSchema")
            cache = McpToolCache(
                id=str(uuid7()),
                server_id=item.id,
                tool_name=str(tool.get("name") or ""),
                description=str(tool.get("description") or ""),
                input_schema=dict(raw_schema) if isinstance(raw_schema, dict) else {},
            )
            session.add(cache)
            tools.append(
                McpToolResponse(
                    name=cache.tool_name,
                    description=cache.description,
                    input_schema=cache.input_schema,
                )
            )
    else:
        rows = await session.scalars(select(McpToolCache).where(McpToolCache.server_id == item.id))
        tools = [
            McpToolResponse(
                name=row.tool_name,
                description=row.description,
                input_schema=row.input_schema,
            )
            for row in rows
        ]
    session.add(
        McpAuditEvent(
            id=str(uuid7()),
            org_id=identity.org_id,
            server_id=item.id,
            user_id=identity.user_id,
            event_type="test",
        )
    )
    await session.commit()
    return McpServerTestResponse(ok=True, tools=tools)


@app.get("/api/v1/admin/mcp/servers/{server_id}/tools", response_model=list[McpToolResponse])
async def list_mcp_server_tools(
    server_id: str,
    identity: Identity = Depends(require_identity),
    session: AsyncSession = Depends(get_session),
) -> list[McpToolResponse]:
    item = await owned_mcp_server(session, server_id, identity)
    rows = await session.scalars(select(McpToolCache).where(McpToolCache.server_id == item.id))
    return [
        McpToolResponse(
            name=row.tool_name,
            description=row.description,
            input_schema=row.input_schema,
        )
        for row in rows
    ]


@app.post("/api/v1/threads/{thread_id}/runs", response_model=RunResponse, status_code=202)
async def create_run(
    thread_id: str,
    body: CreateRunRequest,
    idempotency_key: str = Header(alias="Idempotency-Key", min_length=1, max_length=100),
    identity: Identity = Depends(require_identity),
    session: AsyncSession = Depends(get_session),
) -> RunResponse:
    request_hash = hashlib.sha256(
        f"{thread_id}\0{body.client_message_id}\0{body.content}".encode()
    ).hexdigest()
    try:
        # 显式事务与 Thread 行锁把所有权、幂等、活动 Run、两条消息和 Outbox
        # 作为一个不可分割操作；任何约束冲突都会整体回滚。
        async with session.begin():
            thread = await owned_thread(session, thread_id, identity, lock=True)
            existing = await session.scalar(
                select(Run).where(
                    Run.user_id == identity.user_id, Run.idempotency_key == idempotency_key
                )
            )
            if existing is not None:
                if existing.thread_id != thread_id or existing.request_hash != request_hash:
                    raise HTTPException(
                        status.HTTP_409_CONFLICT,
                        detail={"code": "IDEMPOTENCY_CONFLICT"},
                    )
                return run_dto(existing)
            if thread.active_run_id:
                active = await session.get(Run, thread.active_run_id)
                if active and active.status in {"queued", "running", "cancelling"}:
                    raise HTTPException(
                        status.HTTP_409_CONFLICT,
                        detail={"code": "RUN_ACTIVE", "run_id": thread.active_run_id},
                    )
                # 只清理由崩溃留下且已确认终态的陈旧指针。
                thread.active_run_id = None
            max_sequence = await session.scalar(
                select(func.coalesce(func.max(Message.sequence), 0)).where(
                    Message.thread_id == thread_id
                )
            )
            next_sequence = (max_sequence or 0) + 1
            run_id, user_message_id, assistant_message_id = (
                str(uuid7()),
                str(uuid7()),
                str(uuid7()),
            )
            user_message = Message(
                id=user_message_id,
                thread_id=thread_id,
                run_id=run_id,
                client_message_id=body.client_message_id,
                role="user",
                content=body.content,
                status="completed",
                sequence=next_sequence,
            )
            assistant_message = Message(
                id=assistant_message_id,
                thread_id=thread_id,
                run_id=run_id,
                role="assistant",
                content="",
                status="streaming",
                sequence=next_sequence + 1,
            )
            run = Run(
                id=run_id,
                thread_id=thread_id,
                user_id=identity.user_id,
                input_message_id=user_message_id,
                output_message_id=assistant_message_id,
                idempotency_key=idempotency_key,
                request_hash=request_hash,
            )
            thread.active_run_id = run_id
            thread.updated_at = now_utc()
            if thread.title == "新会话":
                thread.title = body.content.replace("\n", " ").strip()[:40] or "新会话"
            session.add_all([user_message, assistant_message, run])
            await session.flush()
            await append_event(session, run, "run.queued", {"status": "queued"})
            session.add(
                OutboxEvent(
                    id=str(uuid7()),
                    aggregate_id=run_id,
                    event_type="run.queued",
                    payload={"run_id": run_id},
                )
            )
    except IntegrityError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, "请求已存在或会话状态发生变化") from exc
    return run_dto(run)


@app.get("/api/v1/runs/{run_id}", response_model=RunResponse)
async def get_run(
    run_id: str,
    identity: Identity = Depends(require_identity),
    session: AsyncSession = Depends(get_session),
) -> RunResponse:
    return run_dto(await owned_run(session, run_id, identity))


@app.post("/api/v1/runs/{run_id}/cancel", response_model=RunResponse)
async def cancel_run(
    run_id: str,
    identity: Identity = Depends(require_identity),
    session: AsyncSession = Depends(get_session),
) -> RunResponse:
    async with session.begin():
        run = await owned_run(session, run_id, identity, lock=True)
        if run.status in {"succeeded", "failed", "cancelled"}:
            return run_dto(run)
        if not run.cancel_requested:
            run.cancel_requested = True
            run.status = "cancelling"
            await append_event(session, run, "run.cancelling", {"status": "cancelling"})
    try:
        await redis_client.set(f"run:{run.id}:cancel", "1", ex=3600)
    except Exception:  # noqa: S110
        # 数据库取消标志是权威来源，Redis 仅缩短 Worker 感知延迟。
        pass
    return run_dto(run)


def serialize_event(event: RunEvent) -> dict[str, Any]:
    return {
        "id": event.id,
        "seq": event.seq,
        "schema_version": "1.0",
        "type": event.event_type,
        "run_id": event.run_id,
        "thread_id": event.thread_id,
        "occurred_at": event.occurred_at.astimezone(UTC).isoformat(),
        "payload": event.payload,
    }


def snapshot_events(run: Run, message: Message | None) -> list[dict[str, Any]]:
    """构造权威恢复快照。

    快照复用当前 ``last_seq``，客户端将它视作覆盖边界而不是新的生命周期事实；
    因此恢复本身不会修改 Run，也不会因反复重连不断推进序号。
    """
    occurred_at = now_utc().isoformat()
    events: list[dict[str, Any]] = [
        {
            "id": f"snapshot:{run.id}:{run.last_seq}:run",
            "seq": run.last_seq,
            "schema_version": "1.0",
            "type": "run.snapshot",
            "run_id": run.id,
            "thread_id": run.thread_id,
            "occurred_at": occurred_at,
            "payload": {
                "status": run.status,
                "content": message.content if message else "",
                "last_seq": run.last_seq,
            },
        }
    ]
    if message is not None:
        events.append(
            {
                "id": f"snapshot:{run.id}:{run.last_seq}:message",
                "seq": run.last_seq,
                "schema_version": "1.0",
                "type": "message.snapshot",
                "run_id": run.id,
                "thread_id": run.thread_id,
                "occurred_at": occurred_at,
                "payload": {
                    "message_id": message.id,
                    "content": message.content,
                    "status": message.status,
                    "last_seq": run.last_seq,
                },
            }
        )
    return events


@app.get("/api/v1/runs/{run_id}/events")
async def stream_events(
    request: Request,
    run_id: str,
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    cursor: int | None = None,
    identity: Identity = Depends(require_identity),
    session: AsyncSession = Depends(get_session),
) -> StreamingResponse:
    await owned_run(session, run_id, identity)
    after_seq = cursor or 0
    cursor_valid = not last_event_id
    if last_event_id:
        previous = await session.scalar(
            select(RunEvent).where(RunEvent.id == last_event_id, RunEvent.run_id == run_id)
        )
        if previous:
            after_seq = max(after_seq, previous.seq)
            cursor_valid = True
        else:
            # Delta 的 ID 只存在 Redis；保留窗口内仍然可以精确定位。
            try:
                retained = await read_stream_events(redis_client, run_id)
            except Exception:
                retained = []
            matched = next((item for item in retained if item.get("id") == last_event_id), None)
            if matched is not None:
                after_seq = max(after_seq, int(matched["seq"]))
                cursor_valid = True

    async def generate() -> AsyncIterator[str]:
        import asyncio
        import json

        nonlocal after_seq
        if not cursor_valid:
            # 游标不在 MySQL 或 Redis 保留窗口，先覆盖客户端草稿再转入实时跟随。
            async with session_factory() as snapshot_session:
                snapshot_run = await snapshot_session.get(Run, run_id)
                snapshot_message = (
                    await snapshot_session.get(Message, snapshot_run.output_message_id)
                    if snapshot_run
                    else None
                )
            if snapshot_run:
                for envelope in snapshot_events(snapshot_run, snapshot_message):
                    data = json.dumps(envelope, ensure_ascii=False)
                    yield f"id: {envelope['id']}\nevent: {envelope['type']}\ndata: {data}\n\n"
                after_seq = snapshot_run.last_seq
        idle_ticks = 0
        while not await request.is_disconnected():
            async with session_factory() as event_session:
                stored_events = list(
                    await event_session.scalars(
                        select(RunEvent)
                        .where(RunEvent.run_id == run_id, RunEvent.seq > after_seq)
                        .order_by(RunEvent.seq)
                    )
                )
                current_run = await event_session.get(Run, run_id)
            try:
                realtime_events = [
                    item
                    for item in await read_stream_events(redis_client, run_id)
                    if int(item.get("seq", -1)) > after_seq
                ]
            except Exception:
                realtime_events = []
            merged = {event.seq: serialize_event(event) for event in stored_events}
            merged.update({int(item["seq"]): item for item in realtime_events})
            events = [merged[key] for key in sorted(merged)]
            expected_seq = after_seq + 1
            has_gap = False
            for event in events:
                if int(event["seq"]) != expected_seq:
                    has_gap = True
                    break
                expected_seq += 1
            if current_run and current_run.last_seq > after_seq and (not events or has_gap):
                # Redis Stream 丢失会在 seq 上形成缺口，缺口也可能夹在工具事件和
                # message.delta 之间。此时不能静默等待或跳过缺失 Delta，否则刷新后
                # 的活动回复会卡在旧草稿；MySQL 完整草稿作为权威快照覆盖客户端。
                async with session_factory() as snapshot_session:
                    message = await snapshot_session.get(Message, current_run.output_message_id)
                for envelope in snapshot_events(current_run, message):
                    data = json.dumps(envelope, ensure_ascii=False)
                    yield (f"id: {envelope['id']}\nevent: {envelope['type']}\ndata: {data}\n\n")
                after_seq = current_run.last_seq
                continue
            if events:
                idle_ticks = 0
                for event in events:
                    after_seq = int(event["seq"])
                    data = json.dumps(event, ensure_ascii=False)
                    yield f"id: {event['id']}\nevent: {event['type']}\ndata: {data}\n\n"
            else:
                idle_ticks += 1
                if current_run and current_run.status in {"succeeded", "failed", "cancelled"}:
                    break
                ticks_per_heartbeat = max(
                    1, int(settings.sse_heartbeat_seconds / settings.sse_poll_seconds)
                )
                if idle_ticks % ticks_per_heartbeat == 0:
                    yield ": keepalive\n\n"
                await asyncio.sleep(settings.sse_poll_seconds)

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )
