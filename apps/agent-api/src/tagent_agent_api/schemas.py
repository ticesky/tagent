from datetime import datetime

from pydantic import BaseModel, Field


class CreateThreadRequest(BaseModel):
    title: str = Field(default="新会话", min_length=1, max_length=200)


class ThreadResponse(BaseModel):
    id: str
    title: str
    active_run_id: str | None
    created_at: datetime
    updated_at: datetime


class MessageResponse(BaseModel):
    id: str
    thread_id: str
    role: str
    content: str
    status: str
    created_at: datetime


class HistoryRetrievalHitResponse(BaseModel):
    message_id: str
    thread_id: str
    run_id: str
    sequence: int
    role: str
    source_type: str
    score: int
    snippet: str
    content_hash: str
    filter_reasons: list[str] = Field(default_factory=list)
    selected: bool


class HistoryRetrievalResponse(BaseModel):
    id: str
    run_id: str
    thread_id: str
    query_hash: str
    query_preview: str
    trigger_reason: str
    candidate_count: int
    injected_count: int
    hits: list[HistoryRetrievalHitResponse] = Field(default_factory=list)
    created_at: datetime


class CreateRunRequest(BaseModel):
    client_message_id: str = Field(min_length=1, max_length=36)
    content: str = Field(min_length=1, max_length=100_000)


class RunResponse(BaseModel):
    id: str
    thread_id: str
    status: str
    last_seq: int
    error_code: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class MemoryResponse(BaseModel):
    id: str
    content: str
    memory_type: str
    status: str
    confidence: int
    source_run_id: str | None
    created_at: datetime
    updated_at: datetime


class CreateMemoryRequest(BaseModel):
    content: str = Field(min_length=1, max_length=4000)
    memory_type: str = Field(default="fact", min_length=1, max_length=50)


class UpdateMemoryRequest(BaseModel):
    content: str | None = Field(default=None, min_length=1, max_length=4000)
    memory_type: str | None = Field(default=None, min_length=1, max_length=50)
    status: str | None = Field(default=None, pattern="^(active|disabled)$")


class SkillResponse(BaseModel):
    id: str
    scope: str
    org_id: str | None
    user_id: str | None
    skill_key: str
    version: str
    name: str
    description: str
    status: str
    trigger_keywords: list[str]
    always_on: bool
    content: str
    content_sha256: str
    created_at: datetime
    updated_at: datetime


class CreateSkillRequest(BaseModel):
    scope: str = Field(pattern="^(system|org|user)$")
    skill_key: str = Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9_.-]+$")
    version: str = Field(default="1.0.0", min_length=1, max_length=50)
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)
    trigger_keywords: list[str] = Field(default_factory=list, max_length=50)
    always_on: bool = False
    content: str = Field(min_length=1, max_length=1_000_000)
    status: str = Field(default="active", pattern="^(active|disabled)$")


class UpdateSkillRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    trigger_keywords: list[str] | None = Field(default=None, max_length=50)
    always_on: bool | None = None
    content: str | None = Field(default=None, min_length=1, max_length=1_000_000)
    status: str | None = Field(default=None, pattern="^(active|disabled)$")


class SkillValidationResponse(BaseModel):
    ok: bool
    errors: list[str] = Field(default_factory=list)


class McpServerResponse(BaseModel):
    id: str
    name: str
    transport: str
    command: str | None
    args: list[str]
    cwd: str | None
    env: dict[str, str]
    inherit_env: bool
    url: str | None
    headers: dict[str, str]
    credential_header_names: list[str]
    credential_env_names: list[str]
    risk_level: str
    status: str
    allow_http: bool
    allow_private_hosts: bool
    allowed_hosts: list[str]
    created_at: datetime
    updated_at: datetime


class CreateMcpServerRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_-]+$")
    transport: str = Field(pattern="^(stdio|streamable_http)$")
    command: str | None = Field(default=None, max_length=500)
    args: list[str] = Field(default_factory=list, max_length=50)
    cwd: str | None = Field(default=None, max_length=500)
    env: dict[str, str] = Field(default_factory=dict)
    credential_env: dict[str, str] = Field(default_factory=dict)
    inherit_env: bool = False
    url: str | None = Field(default=None, max_length=1000)
    headers: dict[str, str] = Field(default_factory=dict)
    credential_headers: dict[str, str] = Field(default_factory=dict)
    risk_level: str = Field(default="medium", pattern="^(low|medium|high)$")
    status: str = Field(default="disabled", pattern="^(active|disabled)$")
    allow_http: bool = False
    allow_private_hosts: bool = False
    allowed_hosts: list[str] = Field(default_factory=list, max_length=100)


class UpdateMcpServerRequest(BaseModel):
    command: str | None = Field(default=None, max_length=500)
    args: list[str] | None = Field(default=None, max_length=50)
    cwd: str | None = Field(default=None, max_length=500)
    env: dict[str, str] | None = None
    credential_env: dict[str, str] | None = None
    inherit_env: bool | None = None
    url: str | None = Field(default=None, max_length=1000)
    headers: dict[str, str] | None = None
    credential_headers: dict[str, str] | None = None
    risk_level: str | None = Field(default=None, pattern="^(low|medium|high)$")
    status: str | None = Field(default=None, pattern="^(active|disabled)$")
    allow_http: bool | None = None
    allow_private_hosts: bool | None = None
    allowed_hosts: list[str] | None = Field(default=None, max_length=100)


class McpToolResponse(BaseModel):
    name: str
    description: str
    input_schema: dict[str, object]


class McpServerTestResponse(BaseModel):
    ok: bool
    tools: list[McpToolResponse] = Field(default_factory=list)
    error_code: str | None = None
    message: str | None = None
