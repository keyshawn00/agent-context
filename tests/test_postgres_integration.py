"""Opt-in PostgreSQL integration tests.

Set AGENT_CONTEXT_TEST_POSTGRES_URL to a disposable PostgreSQL database URL and
install the ``postgres`` extra to execute these tests. Tests create uniquely named
records and never drop or truncate tables.
"""

import asyncio
import importlib.util
import os
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import func, select, update, text
from sqlalchemy.ext.asyncio import create_async_engine

from agent_context import ContextEngine, DuplicateEdgeError, DuplicatePredecessorError
from agent_context.core.enums import EdgeType
from agent_context.persistence.database import Database
from agent_context.persistence.models import EdgeORM, EventORM, NodeORM, RunORM


PROJECT_ROOT = Path(__file__).resolve().parents[1]
POSTGRES_URL = os.getenv("AGENT_CONTEXT_TEST_POSTGRES_URL")

pytestmark = pytest.mark.skipif(
    not POSTGRES_URL or importlib.util.find_spec("asyncpg") is None,
    reason=(
        "Set AGENT_CONTEXT_TEST_POSTGRES_URL and install the postgres extra "
        "to run PostgreSQL integration tests"
    ),
)


def _migrate(database_url: str) -> None:
    migration_config = Config(str(PROJECT_ROOT / "alembic.ini"))
    migration_config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))

    async def apply_migrations():
        migration_engine = create_async_engine(database_url)
        try:
            async with migration_engine.connect() as connection:
                def upgrade(sync_connection):
                    migration_config.attributes["connection"] = sync_connection
                    command.upgrade(migration_config, "head")

                await connection.run_sync(upgrade)
        finally:
            await migration_engine.dispose()

    asyncio.run(apply_migrations())


async def _new_run(*, pool_size: int = 4, max_overflow: int = 4):
    database_url = Database.normalize_url(POSTGRES_URL)
    engine = ContextEngine(
        database_url,
        pool_size=pool_size,
        max_overflow=max_overflow,
        pool_timeout=15,
        pool_pre_ping=True,
    )
    await engine.initialize()
    unique = str(uuid.uuid4())
    session = await engine.get_or_create_session(
        user_id=f"postgres-test-{unique}",
        session_id=unique,
        agent_id="postgres-integration-test",
    )
    run = await session.start_run(input_text="postgres integration")
    return engine, session, run


@pytest.fixture(scope="module", autouse=True)
def apply_postgres_migrations():
    if not POSTGRES_URL or importlib.util.find_spec("asyncpg") is None:
        return
    _migrate(Database.normalize_url(POSTGRES_URL))


@pytest.mark.asyncio
async def test_postgresql_migrations_and_context_lifecycle():
    engine, _session, run = await _new_run(pool_size=2, max_overflow=1)
    try:
        await run.tracker.add_node(
            node_type="PostgresIntegrationTest",
            payload={"database": "postgresql"},
        )
        await run.complete(output={"ok": True})

        trajectory = await run.navigator.get_trajectory()
        assert len(trajectory["nodes"]) == 1
        assert trajectory["events"][-1]["event_type"] == "RUN_COMPLETED"
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_postgresql_concurrent_event_writes_have_unique_contiguous_sequences():
    engine, _session, run = await _new_run()
    try:
        await asyncio.gather(*[
            run.tracker.record_event(
                "CONCURRENT_TEST_EVENT", payload={"index": index}
            )
            for index in range(24)
        ])

        events = await run.navigator.list_events()
        assert [event["sequence"] for event in events] == list(range(1, 25))
        assert len({event["sequence"] for event in events}) == 24
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_postgresql_concurrent_idempotent_writes_create_one_event():
    engine, _session, run = await _new_run()
    try:
        results = await asyncio.gather(*[
            run.tracker.record_event(
                "IDEMPOTENT_CONCURRENT_EVENT",
                payload={"value": "same"},
                idempotency_key="same-concurrent-key",
            )
            for _ in range(16)
        ])

        assert len({result["id"] for result in results}) == 1
        assert len({result["sequence"] for result in results}) == 1
        events = await run.navigator.list_events()
        assert len(events) == 1
        assert events[0]["idempotency_key"] == "same-concurrent-key"
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_postgresql_idempotency_conflict_does_not_consume_sequence():
    engine, _session, run = await _new_run()
    try:
        first = await run.tracker.record_event(
            "IDEMPOTENCY_TEST", payload={"value": 1}, idempotency_key="fixed-key"
        )
        with pytest.raises(ValueError, match="different event content"):
            await run.tracker.record_event(
                "IDEMPOTENCY_TEST", payload={"value": 2}, idempotency_key="fixed-key"
            )

        events = await run.navigator.list_events()
        assert len(events) == 1
        assert events[0]["id"] == first["id"]
        assert events[0]["sequence"] == 1
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_postgresql_concurrent_run_completion_writes_one_terminal_event():
    engine, _session, run = await _new_run()
    try:
        results = await asyncio.gather(*[
            run.complete(output={"worker": index}) for index in range(12)
        ], return_exceptions=True)

        assert sum(result is None for result in results) == 1
        failures = [result for result in results if isinstance(result, Exception)]
        assert len(failures) == 11
        assert all("already terminal" in str(error) for error in failures)
        events = await run.navigator.list_events(event_type="RUN_COMPLETED")
        assert len(events) == 1
        assert events[0]["sequence"] == 1
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_postgresql_node_edge_event_writes_roll_back_atomically():
    engine, _session, run = await _new_run()
    try:
        first = await run.tracker.add_node(node_type="ExistingNode")

        # Duplicate predecessor declarations are rejected at the SDK boundary;
        # no Node, Edge, Event, or Run sequence mutation may be persisted.
        with pytest.raises(DuplicatePredecessorError):
            await run.tracker.add_node(
                node_type="MustRollback",
                predecessors=[first["id"], first["id"]],
                edge_type=EdgeType.DEPENDS_ON,
            )

        async with engine.database.session_factory() as db:
            node_count = await db.scalar(
                select(func.count()).select_from(NodeORM).where(NodeORM.run_id == run.id)
            )
            edge_count = await db.scalar(
                select(func.count()).select_from(EdgeORM).where(EdgeORM.run_id == run.id)
            )
            event_count = await db.scalar(
                select(func.count()).select_from(EventORM).where(EventORM.run_id == run.id)
            )
            stored_run = await db.get(RunORM, run.id)

        assert node_count == 1
        assert edge_count == 0
        assert event_count == 1
        assert stored_run.last_event_seq == 1
        assert [node["node_type"] for node in await run.navigator.list_nodes()] == ["ExistingNode"]
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_postgresql_pool_releases_connections_and_run_survives_engine_restart():
    engine, session, run = await _new_run(pool_size=2, max_overflow=1)
    run_id = run.id
    session_id = session.id
    try:
        await run.tracker.add_node(node_type="BeforeRestart")
        assert engine.database.engine.pool.checkedout() == 0
    finally:
        await engine.close()

    reopened_engine = ContextEngine(
        Database.normalize_url(POSTGRES_URL), pool_size=2, max_overflow=1
    )
    try:
        await reopened_engine.initialize()
        reopened_session = await reopened_engine.get_or_create_session(
            user_id=f"postgres-test-{session_id}",
            session_id=session_id,
            agent_id="postgres-integration-test",
        )
        reopened_run = await reopened_session.get_run(run_id)
        trajectory = await reopened_run.navigator.get_trajectory()
        assert [node["node_type"] for node in trajectory["nodes"]] == ["BeforeRestart"]
        assert reopened_engine.database.engine.pool.checkedout() == 0
    finally:
        await reopened_engine.close()


@pytest.mark.asyncio
async def test_postgresql_reliability_validation_and_duplicate_edges():
    engine, _session, run = await _new_run()
    try:
        with pytest.raises(ValueError, match="user_id"):
            await engine.get_or_create_session(user_id="   ")
        with pytest.raises(ValueError, match="node_type"):
            await run.tracker.add_node(node_type="  ")
        source = await run.tracker.add_node(node_type="Source")
        target = await run.tracker.add_node(node_type="Target")
        await run.tracker.add_edge(
            source_node_id=source["id"], target_node_id=target["id"]
        )
        before = await run.navigator.list_events()
        with pytest.raises(DuplicateEdgeError):
            await run.tracker.add_edge(
                source_node_id=source["id"], target_node_id=target["id"]
            )
        assert len(await run.navigator.list_events()) == len(before)

        with pytest.raises(DuplicatePredecessorError):
            await run.tracker.add_node(
                node_type="DuplicatePredecessors",
                predecessors=[source["id"], source["id"]],
            )
        assert len(await run.navigator.list_nodes()) == 2

        # The shared opt-in PostgreSQL test database may contain stale RUNNING
        # rows from earlier test sessions. Refresh all RUNNING rows first, then
        # make only this test's Run stale so the assertion is deterministic.
        stale_time = datetime.now(timezone.utc) - timedelta(hours=2)
        fresh_time = datetime.now(timezone.utc)
        async with engine.database.session_factory() as db:
            await db.execute(
                update(RunORM)
                .where(RunORM.status == "RUNNING")
                .values(heartbeat_at=fresh_time)
            )
            await db.execute(
                update(RunORM).where(RunORM.id == run.id).values(heartbeat_at=stale_time)
            )
            await db.commit()
        naive_now = datetime.now(timezone.utc).replace(tzinfo=None)
        recovered = await engine.recover_stale_runs(stale_after=60, now=naive_now)
        assert len(recovered) == 1 and recovered[0]["run_id"] == run.id
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_postgresql_stale_recovery_isolates_failed_run():
    engine, _session, first_run = await _new_run()
    second_engine, _session2, second_run = await _new_run()
    suffix = uuid.uuid4().hex[:12]
    function_name = f"test_fail_stale_{suffix}"
    trigger_name = f"test_fail_stale_{suffix}"
    try:
        async with engine.database.session_factory() as db:
            await db.execute(text(
                f"CREATE FUNCTION {function_name}() RETURNS trigger LANGUAGE plpgsql AS $$ "
                f"BEGIN IF NEW.run_id = '{first_run.id}' THEN "
                f"RAISE EXCEPTION 'forced stale recovery failure'; END IF; RETURN NEW; END; $$"
            ))
            await db.execute(text(
                f"CREATE TRIGGER {trigger_name} BEFORE INSERT ON events "
                f"FOR EACH ROW EXECUTE FUNCTION {function_name}()"
            ))
            await db.execute(
                update(RunORM).where(RunORM.id.in_([first_run.id, second_run.id]))
                .values(heartbeat_at=datetime.now(timezone.utc) - timedelta(hours=2))
            )
            await db.commit()

        recovered = await engine.recover_stale_runs(stale_after=60)
        assert [item["run_id"] for item in recovered] == [second_run.id]
    finally:
        async with engine.database.session_factory() as db:
            await db.execute(text(f"DROP TRIGGER IF EXISTS {trigger_name} ON events"))
            await db.execute(text(f"DROP FUNCTION IF EXISTS {function_name}()"))
            await db.commit()
        await engine.close()
        await second_engine.close()
