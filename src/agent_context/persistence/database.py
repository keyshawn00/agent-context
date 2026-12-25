from sqlalchemy import event
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession


class Database:
    """Async SQLAlchemy database adapter for SQLite and PostgreSQL."""

    def __init__(
        self,
        url: str,
        *,
        echo: bool = False,
        pool_size: int = 5,
        max_overflow: int = 10,
        pool_timeout: float = 30.0,
        pool_recycle: int = 1800,
        pool_pre_ping: bool = True,
    ):
        self.url = self.normalize_url(url)
        parsed_url = make_url(self.url)
        self.dialect_name = parsed_url.get_backend_name()

        if pool_size < 0:
            raise ValueError("pool_size must be >= 0")
        if max_overflow < -1:
            raise ValueError("max_overflow must be >= -1")
        if pool_timeout <= 0:
            raise ValueError("pool_timeout must be greater than zero")
        if pool_recycle < -1:
            raise ValueError("pool_recycle must be >= -1")

        engine_options = {
            "echo": echo,
            "pool_pre_ping": pool_pre_ping,
        }
        # QueuePool settings are intended for network databases. SQLite uses
        # dialect-specific pools (including StaticPool for in-memory databases).
        if self.dialect_name == "postgresql":
            engine_options.update(
                pool_size=pool_size,
                max_overflow=max_overflow,
                pool_timeout=pool_timeout,
                pool_recycle=pool_recycle,
            )

        self.engine = create_async_engine(self.url, **engine_options)
        self.session_factory = async_sessionmaker(
            self.engine, class_=AsyncSession, expire_on_commit=False
        )
        self._sqlite_pragmas_installed = False

    @staticmethod
    def normalize_url(url: str) -> str:
        """Normalize supported SQLAlchemy URLs to their async drivers."""
        if not isinstance(url, str) or not url.strip():
            raise ValueError("database URL must be a non-empty string")

        parsed_url = make_url(url.strip())
        driver = parsed_url.drivername

        if driver == "sqlite":
            parsed_url = parsed_url.set(drivername="sqlite+aiosqlite")
        elif driver in {"postgres", "postgresql"}:
            parsed_url = parsed_url.set(drivername="postgresql+asyncpg")
        elif driver not in {"sqlite+aiosqlite", "postgresql+asyncpg"}:
            raise ValueError(
                "Unsupported database driver. Use sqlite+aiosqlite or "
                "postgresql+asyncpg (plain sqlite/postgresql URLs are normalized)."
            )

        rendered = parsed_url.render_as_string(hide_password=False)
        # SQLAlchemy versions may percent-encode the colon characters in the
        # special SQLite in-memory database name. SQLite expects the literal
        # ``:memory:`` token, not a filesystem path containing encoded colons.
        if parsed_url.get_backend_name() == "sqlite" and parsed_url.database == ":memory:":
            rendered = rendered.replace("/%3Amemory%3A", "/:memory:")
            rendered = rendered.replace("/%3amemory%3a", "/:memory:")
        return rendered

    async def initialize(self) -> None:
        # SQLite foreign keys and lock wait timeout are connection-local settings.
        if self.dialect_name == "sqlite" and not self._sqlite_pragmas_installed:
            @event.listens_for(self.engine.sync_engine, "connect")
            def _configure_sqlite(dbapi_connection, connection_record):
                cursor = dbapi_connection.cursor()
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.execute("PRAGMA busy_timeout=5000")
                cursor.close()

            self._sqlite_pragmas_installed = True

    async def close(self) -> None:
        await self.engine.dispose()
