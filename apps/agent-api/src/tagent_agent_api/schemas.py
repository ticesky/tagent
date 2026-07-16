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
