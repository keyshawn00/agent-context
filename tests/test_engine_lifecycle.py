from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.ext.asyncio import create_async_engine

from agent_context import ContextEngine


PROJECT_ROOT = Path(__file__).resolve().parents[1]


async def migrate(database_url: str) -> None:
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    migration_engine = create_async_engine(database_url)
    try:
        async with migration_engine.connect() as connection:
            def upgrade(sync_connection):
                config.attributes["connection"] = sync_connection
                command.upgrade(config, "head")
            await connection.run_sync(upgrade)
    finally:
        await migration_engine.dispose()


@pytest.mark.asyncio
async def test_initialize_and_close_are_idempotent(tmp_path):
    url = f"sqlite+aiosqlite:///{tmp_path / 'lifecycle.db'}"
    await migrate(url)
    engine = ContextEngine(url)

    await engine.initialize()
    await engine.initialize()
    assert engine.is_initialized is True
    assert engine.is_closed is False

    await engine.close()
    await engine.close()
    assert engine.is_initialized is False
    assert engine.is_closed is True


@pytest.mark.asyncio
async def test_engine_can_be_reinitialized_after_close(tmp_path):
    url = f"sqlite+aiosqlite:///{tmp_path / 'reinitialize.db'}"
    await migrate(url)
    engine = ContextEngine(url)

    await engine.initialize()
    await engine.close()
    await engine.initialize()
    assert engine.is_initialized is True

    session = await engine.get_or_create_session(user_id="u1")
    assert session.id
    await engine.close()


@pytest.mark.asyncio
async def test_async_context_manager_initializes_and_closes_engine(tmp_path):
    url = f"sqlite+aiosqlite:///{tmp_path / 'context-manager.db'}"
    await migrate(url)
    engine = ContextEngine(url)

    async with engine as active_engine:
        assert active_engine is engine
        assert engine.is_initialized is True
        session = await engine.get_or_create_session(user_id="u1")
        assert session.id

    assert engine.is_closed is True


@pytest.mark.asyncio
async def test_context_manager_closes_engine_when_application_raises(tmp_path):
    url = f"sqlite+aiosqlite:///{tmp_path / 'context-manager-error.db'}"
    await migrate(url)
    engine = ContextEngine(url)

    with pytest.raises(RuntimeError, match="application failure"):
        async with engine:
            raise RuntimeError("application failure")

    assert engine.is_closed is True
