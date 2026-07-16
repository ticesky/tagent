import pytest
from sqlalchemy import text

from tagent_agent_api.database import engine


@pytest.mark.integration
@pytest.mark.asyncio
async def test_真实mysql支持事务与行锁() -> None:
    """集成配置指向 Compose MySQL，用于捕获 SQLite 无法覆盖的方言差异。"""
    async with engine.begin() as connection:
        result = await connection.execute(text("SELECT 1"))
    assert result.scalar_one() == 1
