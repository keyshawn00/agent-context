import pytest

from agent_context import ContextEngine
from agent_context.persistence.database import Database


def test_plain_sqlite_url_is_normalized_to_async_driver():
    assert Database.normalize_url("sqlite:///./context.db") == (
        "sqlite+aiosqlite:///./context.db"
    )




def test_sqlite_in_memory_url_preserves_special_database_token():
    assert Database.normalize_url("sqlite+aiosqlite:///:memory:") == (
        "sqlite+aiosqlite:///:memory:"
    )


def test_plain_postgresql_url_is_normalized_to_asyncpg():
    normalized = Database.normalize_url(
        "postgresql://agent:secret@localhost:5432/agent_context"
    )
    assert normalized == (
        "postgresql+asyncpg://agent:secret@localhost:5432/agent_context"
    )


def test_postgres_short_scheme_is_normalized():
    assert Database.normalize_url("postgres://localhost/context") == (
        "postgresql+asyncpg://localhost/context"
    )


def test_async_urls_are_preserved():
    url = "postgresql+asyncpg://agent@localhost/context"
    assert Database.normalize_url(url) == url


def test_sync_non_supported_drivers_are_rejected():
    with pytest.raises(ValueError, match="Unsupported database driver"):
        Database.normalize_url("postgresql+psycopg://localhost/context")


def test_empty_database_url_is_rejected():
    with pytest.raises(ValueError, match="non-empty"):
        Database.normalize_url(" ")


@pytest.mark.asyncio
async def test_context_engine_reads_database_url_from_environment(monkeypatch):
    database_url = "sqlite+aiosqlite:///:memory:"
    monkeypatch.setenv("AGENT_CONTEXT_DATABASE_URL", database_url)

    engine = ContextEngine()
    try:
        assert engine.database.url == database_url
    finally:
        await engine.close()


def test_context_config_loads_environment(monkeypatch):
    from agent_context import ContextConfig

    monkeypatch.setenv("AGENT_CONTEXT_DATABASE_URL", "sqlite+aiosqlite:///:memory:")
    monkeypatch.setenv("AGENT_CONTEXT_ECHO", "true")
    monkeypatch.setenv("AGENT_CONTEXT_POOL_SIZE", "8")
    monkeypatch.setenv("AGENT_CONTEXT_MAX_OVERFLOW", "12")
    monkeypatch.setenv("AGENT_CONTEXT_POOL_TIMEOUT", "12.5")
    monkeypatch.setenv("AGENT_CONTEXT_POOL_RECYCLE", "900")
    monkeypatch.setenv("AGENT_CONTEXT_POOL_PRE_PING", "off")

    config = ContextConfig.from_env()
    assert config.database_url == "sqlite+aiosqlite:///:memory:"
    assert config.echo is True
    assert config.pool_size == 8
    assert config.max_overflow == 12
    assert config.pool_timeout == 12.5
    assert config.pool_recycle == 900
    assert config.pool_pre_ping is False


def test_explicit_context_config_values_override_environment(monkeypatch):
    from agent_context import ContextConfig

    monkeypatch.setenv("AGENT_CONTEXT_POOL_SIZE", "8")
    config = ContextConfig.from_env(pool_size=3)
    assert config.pool_size == 3


def test_invalid_boolean_environment_value_is_rejected(monkeypatch):
    from agent_context import ContextConfig

    monkeypatch.setenv("AGENT_CONTEXT_ECHO", "sometimes")
    with pytest.raises(ValueError, match="AGENT_CONTEXT_ECHO"):
        ContextConfig.from_env()


def test_invalid_numeric_environment_value_is_rejected(monkeypatch):
    from agent_context import ContextConfig

    monkeypatch.setenv("AGENT_CONTEXT_POOL_SIZE", "many")
    with pytest.raises(ValueError, match="AGENT_CONTEXT_POOL_SIZE"):
        ContextConfig.from_env()


def test_context_config_validates_pool_ranges():
    from agent_context import ContextConfig

    with pytest.raises(ValueError, match="pool_size"):
        ContextConfig(pool_size=-1)
    with pytest.raises(ValueError, match="pool_timeout"):
        ContextConfig(pool_timeout=0)


def test_context_engine_accepts_config_object():
    from agent_context import ContextConfig

    config = ContextConfig(database_url="sqlite+aiosqlite:///:memory:", echo=True)
    engine = ContextEngine(config=config)
    assert engine.config is config
    assert engine.database.url == config.database_url


def test_context_config_rejects_non_finite_pool_timeout():
    from agent_context import ContextConfig

    with pytest.raises(ValueError, match="finite number"):
        ContextConfig(pool_timeout=float("nan"))


def test_context_config_rejects_wrong_pool_option_types():
    from agent_context import ContextConfig

    with pytest.raises(ValueError, match="pool_size must be an integer"):
        ContextConfig(pool_size=True)
