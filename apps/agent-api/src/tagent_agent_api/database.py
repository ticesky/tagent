from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from .config import get_settings
from .models import Base

settings = get_settings()
# aiomysql 的 ping 需要 reconnect 参数，SQLAlchemy 的通用 pre_ping 会触发签名不兼容；
# 本地首轮通过 MySQL 健康检查和服务重启保证连接可用，后续可封装专用 ping 策略。
engine = create_async_engine(
    settings.normalized_database_url,
    pool_pre_ping=not settings.normalized_database_url.startswith("mysql+aiomysql://"),
)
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
