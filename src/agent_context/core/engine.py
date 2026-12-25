import asyncio
import logging
import math
from datetime import datetime, timedelta

from sqlalchemy import func, select, update

from agent_context.persistence.database import Database
from agent_context.config import ContextConfig
from agent_context.persistence.models import SessionORM, RunORM, NodeORM, EventORM
from .utils import new_id, utc_now
from .enums import RunStatus, NodeStatus
from .session import AgentSession
from .validation import require_string, require_mapping, normalize_utc, require_positive_seconds


logger = logging.getLogger("agent_context")


class ContextEngine:
    def __init__(
        self,
        database_url: str | None = None,
        *,
        config: ContextConfig | None = None,
        echo: bool | None = None,
        pool_size: int | None = None,
        max_overflow: int | None = None,
        pool_timeout: float | None = None,
        pool_recycle: int | None = None,
        pool_pre_ping: bool | None = None,
    ):
        if config is not None and database_url is not None:
            raise ValueError("Pass either config or database_url, not both")
        if config is None:
            config = ContextConfig.from_env(
                database_url=database_url,
                echo=echo,
                pool_size=pool_size,
                max_overflow=max_overflow,
                pool_timeout=pool_timeout,
                pool_recycle=pool_recycle,
                pool_pre_ping=pool_pre_ping,
            )
        elif any(value is not None for value in (
            echo, pool_size, max_overflow, pool_timeout, pool_recycle, pool_pre_ping
        )):
            raise ValueError("Pass either config or individual database options, not both")

        self.config = config
        self.database = Database(
            config.database_url,
            echo=config.echo,
            pool_size=config.pool_size,
            max_overflow=config.max_overflow,
            pool_timeout=config.pool_timeout,
            pool_recycle=config.pool_recycle,
            pool_pre_ping=config.pool_pre_ping,
        )
        self._lifecycle_lock = asyncio.Lock()
        self._initialized = False
        self._closed = False

    @property
    def is_initialized(self) -> bool:
        return self._initialized and not self._closed

    @property
    def is_closed(self) -> bool:
        return self._closed

    async def initialize(self) -> None:
        """Initialize database hooks. Safe to call repeatedly."""
        async with self._lifecycle_lock:
            if self._initialized and not self._closed:
                return
            try:
                await self.database.initialize()
            except Exception:
                logger.exception("Failed to initialize Agent Context database")
                raise
            self._initialized = True
            self._closed = False
            logger.debug("Agent Context database initialized (%s)", self.database.dialect_name)

    async def close(self) -> None:
        """Dispose the connection pool. Safe to call repeatedly."""
        async with self._lifecycle_lock:
            if self._closed:
                return
            try:
                await self.database.close()
            except Exception:
                logger.exception("Failed to close Agent Context database")
                raise
            finally:
                self._closed = True
                self._initialized = False
            logger.debug("Agent Context database connection pool disposed")

    async def __aenter__(self) -> "ContextEngine":
        await self.initialize()
        return self

    async def __aexit__(self, exc_type, exc, traceback) -> None:
        await self.close()

    async def get_or_create_session(
        self, *, user_id: str, session_id: str | None = None,
        agent_id: str = "text2sql", metadata: dict | None = None
    ) -> AgentSession:
        user_id = require_string(user_id, "user_id", max_length=255)
        agent_id = require_string(agent_id, "agent_id", max_length=100)
        if session_id is not None:
            session_id = require_string(session_id, "session_id", max_length=36)
        metadata = require_mapping(metadata, "metadata", allow_none=True)
        sid = session_id or new_id()
        async with self.database.session_factory() as db:
            result = await db.execute(select(SessionORM).where(SessionORM.id == sid))
            record = result.scalar_one_or_none()
            if record is None:
                record = SessionORM(
                    id=sid, user_id=user_id, agent_id=agent_id,
                    metadata_json=metadata or {}, created_at=utc_now(), updated_at=utc_now()
                )
                db.add(record)
                await db.commit()
            elif record.user_id != user_id:
                raise ValueError("session_id already belongs to a different user_id")
        return AgentSession(self.database, sid)

    async def recover_stale_runs(
        self,
        *,
        stale_after: float | timedelta,
        now: datetime | None = None,
        limit: int | None = None,
    ) -> list[dict]:
        """Mark abandoned RUNNING runs and their RUNNING nodes as INTERRUPTED.

        This operation is opt-in and safe only when active workers periodically call
        ``AgentRun.heartbeat()``. A run is eligible when its last heartbeat (or its
        start time for legacy rows) is older than ``stale_after``. The state change,
        node transitions and events are committed atomically per run.
        """
        if isinstance(stale_after, timedelta):
            seconds = stale_after.total_seconds()
            if not math.isfinite(seconds) or seconds <= 0:
                raise ValueError("stale_after must be a finite value greater than zero")
            timeout = stale_after
        else:
            timeout = timedelta(seconds=require_positive_seconds(stale_after, "stale_after"))
        if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int) or limit < 1):
            raise ValueError("limit must be an integer >= 1")

        now = normalize_utc(now)
        cutoff = now - timeout
        last_activity_before_cutoff = func.coalesce(
            RunORM.heartbeat_at, RunORM.started_at, RunORM.created_at
        ) < cutoff

        async with self.database.session_factory() as db:
            stmt = (
                select(RunORM.id)
                .where(RunORM.status == RunStatus.RUNNING.value, last_activity_before_cutoff)
                .order_by(func.coalesce(RunORM.heartbeat_at, RunORM.started_at, RunORM.created_at))
            )
            if limit is not None:
                stmt = stmt.limit(limit)
            candidate_ids = list((await db.execute(stmt)).scalars().all())

        recovered: list[dict] = []
        for run_id in candidate_ids:
            recovered_at = now
            recovered_item = None
            try:
                async with self.database.session_factory() as db:
                    async with db.begin():
                        running_nodes_result = await db.execute(
                            select(NodeORM).where(
                                NodeORM.run_id == run_id,
                                NodeORM.status == NodeStatus.RUNNING.value,
                            ).order_by(NodeORM.created_at, NodeORM.id)
                        )
                        running_nodes = list(running_nodes_result.scalars().all())

                        # Claim the run using a conditional UPDATE. A concurrent heartbeat
                        # or another recovery worker makes the stale predicate false.
                        reserved_count = len(running_nodes) + 1  # one event per node + RUN_INTERRUPTED
                        claimed = await db.execute(
                            update(RunORM)
                            .where(
                                RunORM.id == run_id,
                                RunORM.status == RunStatus.RUNNING.value,
                                last_activity_before_cutoff,
                            )
                            .values(
                                status=RunStatus.INTERRUPTED.value,
                                finished_at=recovered_at,
                                last_event_seq=RunORM.last_event_seq + reserved_count,
                            )
                            .returning(RunORM.last_event_seq)
                        )
                        last_sequence = claimed.scalar_one_or_none()
                        if last_sequence is None:
                            continue

                        first_sequence = last_sequence - reserved_count + 1
                        for index, node in enumerate(running_nodes):
                            node.status = NodeStatus.INTERRUPTED.value
                            node.version += 1
                            node.updated_at = recovered_at
                            db.add(EventORM(
                                id=new_id(), run_id=run_id, node_id=node.id,
                                sequence=first_sequence + index,
                                event_type="NODE_INTERRUPTED",
                                payload_json={"reason": "run_stale", "status": NodeStatus.INTERRUPTED.value},
                                created_at=recovered_at,
                            ))

                        db.add(EventORM(
                            id=new_id(), run_id=run_id, node_id=None,
                            sequence=last_sequence, event_type="RUN_INTERRUPTED",
                            payload_json={
                                "reason": "heartbeat_timeout",
                                "stale_after_seconds": timeout.total_seconds(),
                                "interrupted_node_count": len(running_nodes),
                            },
                            created_at=recovered_at,
                        ))

                        recovered_item = {
                            "run_id": run_id,
                            "status": RunStatus.INTERRUPTED.value,
                            "interrupted_node_count": len(running_nodes),
                            "last_event_sequence": last_sequence,
                        }
                if recovered_item is not None:
                    recovered.append(recovered_item)
            except Exception:
                # Isolate failures per candidate: one corrupt/contended Run must not
                # prevent independent stale Runs from being recovered.
                logger.exception("Failed to recover stale Agent Context Run %s", run_id)

        return recovered
