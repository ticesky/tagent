from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from .config import get_settings
from .models import Base

settings = get_settings()
engine = create_async_engine(settings.database_url, pool_pre_ping=True)
session_factory = async_sessionmaker(engine, expire_on_commit=False)


async def get_session() -> AsyncIterator[AsyncSession]:
    async with session_factory() as session:
        yield session


async def create_schema() -> None:
    """仅为首轮本地启动创建表。

    ``create_all`` 不会修改已有表；正式升级必须在后续补充 Alembic 迁移，不能依赖它
    演进生产数据库。
    """
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
