from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from tagent_agent_api.models import Base

from .config import get_worker_settings

settings = get_worker_settings()

# Worker 使用 asyncio.run + Celery 子进程调度，每次任务可能落在不同事件循环里；
# 这里显式禁用连接池复用，避免把上一轮 loop 里的连接拿到下一轮继续用。
database_url = settings.database_url.replace("mysql+asyncmy://", "mysql+aiomysql://", 1)
engine = create_async_engine(
    database_url,
    poolclass=NullPool,
    pool_pre_ping=False,
)
session_factory = async_sessionmaker(engine, expire_on_commit=False)


async def get_session() -> AsyncIterator[AsyncSession]:
    async with session_factory() as session:
        yield session


async def create_schema() -> None:
    """Worker 的启动/恢复路径也允许建表，但仍不负责迁移。"""
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
