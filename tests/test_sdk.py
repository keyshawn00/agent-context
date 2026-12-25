import asyncio
from pathlib import Path
from datetime import datetime, timedelta, timezone

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from alembic import migration
from alembic.autogenerate import compare_metadata
from sqlalchemy.ext.asyncio import create_async_engine

from agent_context import ContextEngine, NodeStatus, DuplicateEdgeError, DuplicatePredecessorError
from agent_context.core.enums import EdgeType
from agent_context.persistence.models import Base


PROJECT_ROOT = Path(__file__).resolve().parents[1]


async def migrate_database(database_url: str) -> None:
    """Apply the real Alembic schema to an isolated test database."""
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


async def make_engine(tmp_path, name="context.db"):
    database_url = f"sqlite+aiosqlite:///{tmp_path / name}"
    await migrate_database(database_url)
    engine = ContextEngine(database_url)
    await engine.initialize()
    return engine


@pytest.mark.asyncio
async def test_session_run_trajectory_and_version(tmp_path):
    engine = await make_engine(tmp_path)
    try:
        session = await engine.get_or_create_session(user_id="u1", session_id="s1")
        run = await session.start_run(input_text="show top customers")

        question = await run.tracker.add_node(
            node_type="Question", payload={"text": "show top customers"}
        )
        draft = await run.tracker.add_node(
            node_type="SQLDraft", payload={"sql": "select 1"},
            predecessors=[question["id"]],
        )
        updated = await run.tracker.update_node(
            draft["id"], payload={"sql": "select 2"}
        )
        assert updated["version"] == 2

        trajectory = await run.navigator.get_trajectory()
        assert len(trajectory["nodes"]) == 2
        assert len(trajectory["edges"]) == 1
        assert [e["sequence"] for e in trajectory["events"]] == [1, 2, 3]

        await run.complete(output={"ok": True})
        trajectory = await run.navigator.get_trajectory()
        assert [e["sequence"] for e in trajectory["events"]] == [1, 2, 3, 4]
        assert trajectory["events"][-1]["event_type"] == "RUN_COMPLETED"
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_cannot_write_to_completed_run(tmp_path):
    engine = await make_engine(tmp_path, "closed.db")
    try:
        session = await engine.get_or_create_session(user_id="u1")
        run = await session.start_run()
        await run.complete()
        with pytest.raises(ValueError, match="Cannot write to run"):
            await run.tracker.add_node(node_type="LateNode")
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_node_edge_event_are_rolled_back_together_on_event_failure(tmp_path):
    engine = await make_engine(tmp_path, "atomic.db")
    try:
        session = await engine.get_or_create_session(user_id="u1")
        run = await session.start_run()
        first = await run.tracker.add_node(node_type="Question")

        # Simulate a persistence failure at the final step of add_node. The node,
        # edge, event and sequence increment must all roll back in one transaction.
        async with engine.database.engine.begin() as connection:
            await connection.execute(text("""
                CREATE TRIGGER reject_test_events
                BEFORE INSERT ON events
                BEGIN
                    SELECT RAISE(ABORT, 'simulated event write failure');
                END;
            """))

        with pytest.raises(DBAPIError, match="simulated event write failure"):
            await run.tracker.add_node(
                node_type="SQLDraft", predecessors=[first["id"]]
            )

        async with engine.database.engine.begin() as connection:
            await connection.execute(text("DROP TRIGGER reject_test_events"))

        trajectory = await run.navigator.get_trajectory()
        assert len(trajectory["nodes"]) == 1
        assert len(trajectory["edges"]) == 0
        assert [event["sequence"] for event in trajectory["events"]] == [1]

        # The rolled-back sequence allocation is reusable; no event-number gap.
        second = await run.tracker.add_node(
            node_type="SQLDraft", predecessors=[first["id"]]
        )
        assert second["id"]
        trajectory = await run.navigator.get_trajectory()
        assert [event["sequence"] for event in trajectory["events"]] == [1, 2]
        assert len(trajectory["edges"]) == 1
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_concurrent_node_writes_have_unique_contiguous_event_sequences(tmp_path):
    engine = await make_engine(tmp_path, "concurrent.db")
    try:
        session = await engine.get_or_create_session(user_id="u1")
        run = await session.start_run()

        versioned = await run.tracker.add_node(node_type="VersionedNode")
        results = await asyncio.gather(*[
            run.tracker.add_node(node_type="ParallelTask", payload={"index": i})
            for i in range(16)
        ])
        assert len({item["id"] for item in results}) == 16

        await asyncio.gather(*[
            run.tracker.update_node(versioned["id"], payload={"update": i})
            for i in range(8)
        ])

        trajectory = await run.navigator.get_trajectory()
        sequences = [event["sequence"] for event in trajectory["events"]]
        assert sequences == list(range(1, 26))
        persisted_node = next(
            node for node in trajectory["nodes"] if node["id"] == versioned["id"]
        )
        assert persisted_node["version"] == 9
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_depends_on_cycle_is_rejected(tmp_path):
    engine = await make_engine(tmp_path, "cycle.db")
    try:
        session = await engine.get_or_create_session(user_id="u1")
        run = await session.start_run()
        a = await run.tracker.add_node(node_type="A")
        b = await run.tracker.add_node(node_type="B")
        c = await run.tracker.add_node(node_type="C")

        await run.tracker.add_edge(source_node_id=a["id"], target_node_id=b["id"])
        await run.tracker.add_edge(source_node_id=b["id"], target_node_id=c["id"])
        with pytest.raises(ValueError, match="create a cycle"):
            await run.tracker.add_edge(
                source_node_id=c["id"], target_node_id=a["id"]
            )

        trajectory = await run.navigator.get_trajectory()
        assert len(trajectory["edges"]) == 2
        assert [event["sequence"] for event in trajectory["events"]] == [1, 2, 3, 4, 5]
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_run_can_be_reopened_after_engine_restart(tmp_path):
    database_url = f"sqlite+aiosqlite:///{tmp_path / 'restart.db'}"
    await migrate_database(database_url)

    first_engine = ContextEngine(database_url)
    await first_engine.initialize()
    session = await first_engine.get_or_create_session(
        user_id="u1", session_id="persistent-session"
    )
    run = await session.start_run(input_text="persist me")
    node = await run.tracker.add_node(
        node_type="SQLDraft", payload={"sql": "select 42"}
    )
    await run.complete(output={"answer": 42})
    run_id = run.id
    await first_engine.close()

    second_engine = ContextEngine(database_url)
    await second_engine.initialize()
    try:
        reopened_session = await second_engine.get_or_create_session(
            user_id="u1", session_id="persistent-session"
        )
        reopened_run = await reopened_session.get_run(run_id)
        trajectory = await reopened_run.navigator.get_trajectory()
        assert trajectory["nodes"][0]["id"] == node["id"]
        assert trajectory["nodes"][0]["payload"] == {"sql": "select 42"}
        assert trajectory["events"][-1]["event_type"] == "RUN_COMPLETED"
        assert [event["sequence"] for event in trajectory["events"]] == [1, 2]
    finally:
        await second_engine.close()


@pytest.mark.asyncio
async def test_concurrent_run_completion_only_writes_one_terminal_event(tmp_path):
    engine = await make_engine(tmp_path, "finish-race.db")
    try:
        session = await engine.get_or_create_session(user_id="u1")
        run = await session.start_run()
        outcomes = await asyncio.gather(
            run.complete(output={"winner": 1}),
            run.fail(error="loser"),
            return_exceptions=True,
        )
        assert sum(not isinstance(item, Exception) for item in outcomes) == 1
        assert sum(isinstance(item, ValueError) for item in outcomes) == 1
        events = await run.navigator.list_events()
        terminal_events = [e for e in events if e["event_type"].startswith("RUN_")]
        assert len(terminal_events) == 1
        assert [event["sequence"] for event in events] == [1]
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_edges_cannot_cross_run_boundaries(tmp_path):
    engine = await make_engine(tmp_path, "run-boundary.db")
    try:
        session = await engine.get_or_create_session(user_id="u1")
        run_one = await session.start_run()
        run_two = await session.start_run()
        source = await run_one.tracker.add_node(node_type="Source")
        foreign_target = await run_two.tracker.add_node(node_type="Target")

        with pytest.raises(ValueError, match="Target node does not belong"):
            await run_one.tracker.add_edge(
                source_node_id=source["id"],
                target_node_id=foreign_target["id"],
            )

        trajectory = await run_one.navigator.get_trajectory()
        assert trajectory["edges"] == []
        assert [event["sequence"] for event in trajectory["events"]] == [1]
    finally:
        await engine.close()


def test_alembic_schema_matches_orm_metadata(tmp_path):
    """Keep the checked-in migration and SQLAlchemy models in sync."""
    database_url = f"sqlite:///{tmp_path / 'schema-check.db'}"
    sync_engine = create_engine(database_url)
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", database_url)
    try:
        with sync_engine.connect() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
            differences = compare_metadata(
                migration.MigrationContext.configure(connection), Base.metadata
            )
            assert differences == []
    finally:
        sync_engine.dispose()


@pytest.mark.asyncio
async def test_langgraph_text2sql_flow_records_repair_and_execution(tmp_path):
    pytest.importorskip("langgraph")
    from agent_context.integrations.text2sql_graph import build_text2sql_graph, run_text2sql

    engine = await make_engine(tmp_path, "langgraph-success.db")
    try:
        session = await engine.get_or_create_session(user_id="u1")
        run = await session.start_run(input_text="top products")
        calls = {"generated": 0, "repaired": 0}

        async def schema_provider(_question):
            return "sales(product_name, amount)"

        async def sql_generator(_question, _schema):
            calls["generated"] += 1
            return "SELECT product, SUM(amount) FROM sales GROUP BY product"

        async def sql_repairer(_sql, _error, _schema):
            calls["repaired"] += 1
            return "SELECT product_name, SUM(amount) FROM sales GROUP BY product_name"

        async def sql_executor(_sql):
            return [{"product_name": "Keyboard", "total": 100}]

        graph = build_text2sql_graph(
            schema_provider=schema_provider,
            sql_generator=sql_generator,
            sql_repairer=sql_repairer,
            sql_executor=sql_executor,
            context_run=run,
            max_repairs=2,
        )
        result = await run_text2sql(graph, "top products", context_run=run)

        assert calls == {"generated": 1, "repaired": 1}
        assert result["repair_attempts"] == 1
        assert result["rows"][0]["product_name"] == "Keyboard"
        assert result["answer"] == "Query returned 1 row(s)."

        trajectory = await run.navigator.get_trajectory()
        node_types = [node["node_type"] for node in trajectory["nodes"]]
        assert node_types == [
            "Question", "SchemaContext", "SQLDraft", "SQLValidation",
            "SQLRepair", "SQLValidation", "SQLExecution", "Answer",
        ]
        assert len(trajectory["edges"]) == len(trajectory["nodes"]) - 1
        assert trajectory["events"][-1]["event_type"] == "RUN_COMPLETED"
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_langgraph_validation_failure_marks_context_run_failed(tmp_path):
    pytest.importorskip("langgraph")
    from agent_context.integrations.text2sql_graph import (
        SQLValidationError, build_text2sql_graph, run_text2sql,
    )
    from agent_context.persistence.models import RunORM

    engine = await make_engine(tmp_path, "langgraph-failure.db")
    try:
        session = await engine.get_or_create_session(user_id="u1")
        run = await session.start_run(input_text="drop table")

        async def schema_provider(_question):
            return "sales(product_name, amount)"

        async def sql_generator(_question, _schema):
            return "DROP TABLE sales"

        async def sql_repairer(_sql, _error, _schema):
            return "DROP TABLE sales"

        async def sql_executor(_sql):
            raise AssertionError("Invalid SQL must never reach execution")

        graph = build_text2sql_graph(
            schema_provider=schema_provider,
            sql_generator=sql_generator,
            sql_repairer=sql_repairer,
            sql_executor=sql_executor,
            context_run=run,
            max_repairs=0,
        )
        with pytest.raises(SQLValidationError):
            await run_text2sql(graph, "drop table", context_run=run)

        async with engine.database.session_factory() as db:
            persisted_run = await db.get(RunORM, run.id)
            assert persisted_run.status == "FAILED"
        trajectory = await run.navigator.get_trajectory()
        assert trajectory["nodes"][-1]["status"] == "FAILED"
        assert trajectory["events"][-1]["event_type"] == "RUN_FAILED"
    finally:
        await engine.close()


def test_read_query_validation_rejects_write_statements():
    from agent_context.integrations.sql_validation import validate_read_query

    assert validate_read_query("SELECT 1") == (True, None)
    assert validate_read_query("WITH x AS (SELECT 1) SELECT * FROM x")[0] is True
    assert validate_read_query("DROP TABLE sales")[0] is False
    assert validate_read_query("SELECT 1; DELETE FROM sales")[0] is False


def test_schema_aware_validation_rejects_unknown_columns():
    pytest.importorskip("sqlglot")
    from agent_context.integrations.sql_validation import validate_read_query

    schema = "sales(product_name TEXT, amount REAL)"
    assert validate_read_query(
        "SELECT product_name, SUM(amount) FROM sales GROUP BY product_name",
        schema=schema,
    ) == (True, None)
    valid, error = validate_read_query(
        "SELECT product, SUM(amount) FROM sales GROUP BY product",
        schema=schema,
    )
    assert valid is False
    assert "product" in error


@pytest.mark.asyncio
async def test_langchain_callback_records_tool_span_without_capturing_content(tmp_path):
    pytest.importorskip("langchain_core")
    from uuid import uuid4
    from agent_context.integrations.langchain import ContextCallbackHandler

    engine = await make_engine(tmp_path, "langchain-callback.db")
    try:
        session = await engine.get_or_create_session(user_id="u1")
        run = await session.start_run(input_text="search schema")
        handler = ContextCallbackHandler(run)
        callback_run_id = uuid4()
        await handler.on_tool_start(
            {"name": "schema_lookup"},
            "sensitive tool input",
            run_id=callback_run_id,
        )
        await handler.on_tool_end("sensitive tool output", run_id=callback_run_id)

        trajectory = await run.navigator.get_trajectory()
        assert len(trajectory["nodes"]) == 1
        node = trajectory["nodes"][0]
        assert node["node_type"] == "ToolCall"
        assert node["name"] == "schema_lookup"
        assert node["status"] == "COMPLETED"
        assert node["payload"]["content_captured"] is False
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_node_context_manager_completes_and_preserves_payload(tmp_path):
    engine = await make_engine(tmp_path, "node-context.db")
    try:
        session = await engine.get_or_create_session(user_id="u1")
        run = await session.start_run()
        async with run.tracker.node(
            "SQLDraft", name="generate_sql", input={"question": "top sales"},
            payload={"attempt": 1},
        ) as node:
            await node.set_output({"sql": "SELECT 1"})
            await node.update_payload({"model": "test-model"})
            node_id = node.id

        saved = await run.navigator.get_node(node_id)
        assert saved["status"] == "COMPLETED"
        assert saved["payload"] == {
            "attempt": 1, "input": {"question": "top sales"},
            "output": {"sql": "SELECT 1"}, "model": "test-model",
        }
        assert saved["version"] == 4
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_node_context_manager_marks_failed_and_reraises(tmp_path):
    engine = await make_engine(tmp_path, "node-failed.db")
    try:
        session = await engine.get_or_create_session(user_id="u1")
        run = await session.start_run()
        node_id = None
        with pytest.raises(RuntimeError, match="boom"):
            async with run.tracker.node("RiskyStep") as node:
                node_id = node.id
                raise RuntimeError("boom")
        saved = await run.navigator.get_node(node_id)
        assert saved["status"] == "FAILED"
        assert saved["payload"]["error"] == "RuntimeError: boom"
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_navigator_filters_and_custom_events(tmp_path):
    engine = await make_engine(tmp_path, "navigator-api.db")
    try:
        session = await engine.get_or_create_session(user_id="u1")
        run = await session.start_run()
        first = await run.tracker.add_node(node_type="SQLDraft")
        second = await run.tracker.add_node(node_type="SQLExecution", status=NodeStatus.RUNNING)
        await run.tracker.record_event(
            "BUSINESS_VALIDATION_PASSED", node_id=second["id"],
            payload={"rule": "read_only"},
        )
        assert (await run.navigator.get_node("missing")) is None
        assert len(await run.navigator.list_nodes(status="RUNNING")) == 1
        assert len(await run.navigator.list_nodes(node_type="SQLDraft", limit=1)) == 1
        events = await run.navigator.list_events(event_type="BUSINESS_VALIDATION_PASSED")
        assert len(events) == 1
        assert events[0]["payload"] == {"rule": "read_only"}
        assert (await run.navigator.list_events(after_sequence=2))[0]["sequence"] == 3
        with pytest.raises(ValueError, match="Node not found"):
            await run.tracker.record_event("BAD_EVENT", node_id="missing")
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_custom_events_cannot_be_written_after_run_completion(tmp_path):
    engine = await make_engine(tmp_path, "custom-event-closed.db")
    try:
        session = await engine.get_or_create_session(user_id="u1")
        run = await session.start_run()
        await run.complete()
        with pytest.raises(ValueError, match="Cannot write to run"):
            await run.tracker.record_event("TOO_LATE")
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_recover_stale_run_interrupts_running_nodes_atomically(tmp_path):
    engine = await make_engine(tmp_path, "stale-recovery.db")
    try:
        session = await engine.get_or_create_session(user_id="u1")
        run = await session.start_run(input_text="recover me")
        node = await run.tracker.add_node(
            node_type="LongTask", name="in_progress", status=NodeStatus.RUNNING,
            payload={"task": "work"},
        )
        stale_now = datetime.now(timezone.utc) + timedelta(hours=2)
        async with engine.database.session_factory() as db:
            from sqlalchemy import update
            from agent_context.persistence.models import RunORM
            await db.execute(
                update(RunORM).where(RunORM.id == run.id)
                .values(heartbeat_at=stale_now - timedelta(hours=2))
            )
            await db.commit()

        recovered = await engine.recover_stale_runs(
            stale_after=timedelta(minutes=10), now=stale_now
        )
        assert recovered == [{
            "run_id": run.id, "status": "INTERRUPTED",
            "interrupted_node_count": 1, "last_event_sequence": 3,
        }]
        saved_node = await run.navigator.get_node(node["id"])
        assert saved_node["status"] == "INTERRUPTED"
        events = await run.navigator.list_events()
        assert [event["event_type"] for event in events] == [
            "NODE_CREATED", "NODE_INTERRUPTED", "RUN_INTERRUPTED"
        ]
        assert [event["sequence"] for event in events] == [1, 2, 3]
        assert await engine.recover_stale_runs(
            stale_after=timedelta(minutes=10), now=stale_now
        ) == []
    finally:
        await engine.close()

@pytest.mark.asyncio
async def test_heartbeat_prevents_stale_run_recovery(tmp_path):
    engine = await make_engine(tmp_path, "heartbeat.db")
    try:
        session = await engine.get_or_create_session(user_id="u1")
        run = await session.start_run()
        heartbeat_at = await run.heartbeat()
        assert heartbeat_at
        future = datetime.now(timezone.utc) + timedelta(seconds=1)
        recovered = await engine.recover_stale_runs(
            stale_after=timedelta(minutes=5), now=future
        )
        assert recovered == []
        await run.complete()
        with pytest.raises(ValueError, match="Cannot heartbeat run"):
            await run.heartbeat()
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_tracker_activity_refreshes_run_heartbeat(tmp_path):
    engine = await make_engine(tmp_path, "tracker-heartbeat.db")
    try:
        session = await engine.get_or_create_session(user_id="u1")
        run = await session.start_run()
        async with engine.database.session_factory() as db:
            from agent_context.persistence.models import RunORM
            before = await db.get(RunORM, run.id)
            original_heartbeat = before.heartbeat_at
        await asyncio.sleep(0.01)
        await run.tracker.add_node(node_type="Activity")
        async with engine.database.session_factory() as db:
            after = await db.get(RunORM, run.id)
            assert after.heartbeat_at >= original_heartbeat
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_checkpoint_save_get_latest_and_list(tmp_path):
    engine = await make_engine(tmp_path, "checkpoint-api.db")
    try:
        session = await engine.get_or_create_session(user_id="u1")
        run = await session.start_run()
        first = await run.tracker.add_node(node_type="Question", payload={"text": "top products"})
        saved = await run.checkpoint.save(
            state_snapshot={"messages": [{"role": "user", "content": "top products"}]},
            graph_snapshot={"graph_version": 1},
        )
        assert saved["run_id"] == run.id
        assert saved["event_sequence"] == 1
        assert saved["frontier"]
        assert saved["state_snapshot"]["messages"][0]["content"] == "top products"
        assert (await run.checkpoint.get(saved["id"]))["id"] == saved["id"]
        assert (await run.checkpoint.latest())["id"] == saved["id"]

        second = await run.checkpoint.save(
            state_snapshot={"step": "schema_loaded"}, event_sequence=0
        )
        items = await run.checkpoint.list()
        assert len(items) == 2
        assert [item["event_sequence"] for item in items] == [0, 1]
        assert (await run.checkpoint.list(limit=1, offset=1))[0]["id"] == saved["id"]
        assert await run.checkpoint.get("missing") is None
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_checkpoint_resume_context_returns_only_events_after_boundary(tmp_path):
    engine = await make_engine(tmp_path, "checkpoint-resume-context.db")
    try:
        session = await engine.get_or_create_session(user_id="u1")
        run = await session.start_run()
        await run.tracker.add_node(node_type="Question")  # sequence 1
        checkpoint = await run.checkpoint.save(state_snapshot={"current_step": "question"})
        await run.tracker.add_node(node_type="SchemaContext")  # sequence 2
        await run.tracker.add_node(node_type="SQLDraft")  # sequence 3

        resume = await run.checkpoint.resume_context(checkpoint["id"])
        assert resume["checkpoint"]["id"] == checkpoint["id"]
        assert [event["sequence"] for event in resume["events_after_checkpoint"]] == [2, 3]
        latest_resume = await run.checkpoint.resume_context()
        assert latest_resume["checkpoint"]["id"] == checkpoint["id"]
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_checkpoint_rejects_future_sequence_and_non_running_run(tmp_path):
    engine = await make_engine(tmp_path, "checkpoint-validation.db")
    try:
        session = await engine.get_or_create_session(user_id="u1")
        run = await session.start_run()
        with pytest.raises(ValueError, match="ahead of run event sequence"):
            await run.checkpoint.save(state_snapshot={}, event_sequence=1)
        await run.complete()
        with pytest.raises(ValueError, match="expected RUNNING"):
            await run.checkpoint.save(state_snapshot={})
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_idempotent_event_returns_original_without_advancing_sequence(tmp_path):
    engine = await make_engine(tmp_path, "idempotent-event.db")
    try:
        session = await engine.get_or_create_session(user_id="u1")
        run = await session.start_run()
        first = await run.tracker.record_event(
            "PAYMENT_STATUS", payload={"status": "accepted"},
            idempotency_key="payment-123",
        )
        retry = await run.tracker.record_event(
            "PAYMENT_STATUS", payload={"status": "accepted"},
            idempotency_key="payment-123",
        )
        assert retry["id"] == first["id"]
        assert retry["sequence"] == first["sequence"]
        persisted = await run.navigator.list_events()
        assert len(persisted) == 1
        assert persisted[0]["idempotency_key"] == "payment-123"
        assert persisted[0]["sequence"] == 1
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_idempotency_key_rejects_different_payload(tmp_path):
    engine = await make_engine(tmp_path, "idempotent-conflict.db")
    try:
        session = await engine.get_or_create_session(user_id="u1")
        run = await session.start_run()
        await run.tracker.record_event(
            "JOB_FINISHED", payload={"result": "ok"}, idempotency_key="job-1"
        )
        with pytest.raises(ValueError, match="different event content"):
            await run.tracker.record_event(
                "JOB_FINISHED", payload={"result": "failed"}, idempotency_key="job-1"
            )
        assert len(await run.navigator.list_events()) == 1
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_concurrent_idempotent_event_writes_create_one_event(tmp_path):
    engine = await make_engine(tmp_path, "idempotent-concurrent.db")
    try:
        session = await engine.get_or_create_session(user_id="u1")
        run = await session.start_run()
        results = await asyncio.gather(*[
            run.tracker.record_event(
                "TASK_DONE", payload={"task": "same"}, idempotency_key="task-same"
            ) for _ in range(8)
        ])
        assert len({item["id"] for item in results}) == 1
        persisted = await run.navigator.list_events()
        assert len(persisted) == 1
        assert persisted[0]["sequence"] == 1
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_replay_events_reduces_state_without_executing_side_effects(tmp_path):
    engine = await make_engine(tmp_path, "event-replay.db")
    try:
        session = await engine.get_or_create_session(user_id="u1")
        run = await session.start_run()
        await run.tracker.record_event("VALUE_ADDED", payload={"value": 2})
        await run.tracker.record_event("VALUE_ADDED", payload={"value": 3})
        calls = []

        def reducer(state, event):
            calls.append(event["sequence"])
            return state + event["payload"].get("value", 0)

        replay = await run.navigator.replay_events(0, reducer)
        assert replay["state"] == 5
        assert replay["applied_event_count"] == 2
        assert calls == [1, 2]
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_replay_detects_event_sequence_gap(tmp_path):
    from agent_context import EventReplayError

    engine = await make_engine(tmp_path, "event-gap.db")
    try:
        session = await engine.get_or_create_session(user_id="u1")
        run = await session.start_run()
        await run.tracker.record_event("FIRST", payload={})
        await run.tracker.record_event("SECOND", payload={})
        async with engine.database.engine.begin() as connection:
            await connection.execute(text("DELETE FROM events WHERE run_id = :run_id AND sequence = 1"), {"run_id": run.id})
        with pytest.raises(EventReplayError, match="sequence gap"):
            await run.navigator.replay_events({}, lambda state, event: state)
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_idempotent_retry_cannot_write_after_run_completion(tmp_path):
    engine = await make_engine(tmp_path, "idempotent-terminal.db")
    try:
        session = await engine.get_or_create_session(user_id="u1")
        run = await session.start_run()
        await run.tracker.record_event(
            "DONE", payload={"ok": True}, idempotency_key="done-1"
        )
        await run.complete()
        with pytest.raises(ValueError, match="Cannot write to run"):
            await run.tracker.record_event(
                "DONE", payload={"ok": True}, idempotency_key="done-1"
            )
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_operation_journal_records_success_and_is_idempotent(tmp_path):
    engine = await make_engine(tmp_path, "operation-success.db")
    try:
        session = await engine.get_or_create_session(user_id="u1")
        run = await session.start_run()
        started = await run.tracker.start_operation(
            "invoice-42", "SEND_INVOICE", payload={"invoice_id": 42}
        )
        started_retry = await run.tracker.start_operation(
            "invoice-42", "SEND_INVOICE", payload={"invoice_id": 42}
        )
        assert started_retry["id"] == started["id"]

        completed = await run.tracker.complete_operation(
            "invoice-42", result={"message_id": "msg-123"}
        )
        completed_retry = await run.tracker.complete_operation(
            "invoice-42", result={"message_id": "msg-123"}
        )
        assert completed_retry["id"] == completed["id"]

        operations = await run.navigator.list_operations()
        assert len(operations) == 1
        assert operations[0]["status"] == "SUCCEEDED"
        assert operations[0]["result"] == {"message_id": "msg-123"}
        assert await run.navigator.list_unresolved_operations() == []
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_operation_journal_requires_start_and_reports_failure(tmp_path):
    engine = await make_engine(tmp_path, "operation-failure.db")
    try:
        session = await engine.get_or_create_session(user_id="u1")
        run = await session.start_run()
        with pytest.raises(ValueError, match="has not been started"):
            await run.tracker.complete_operation("missing-operation")

        await run.tracker.start_operation("job-9", "EXPORT_REPORT")
        await run.tracker.fail_operation("job-9", error="remote service rejected request")
        operations = await run.navigator.list_operations()
        assert operations[0]["status"] == "FAILED"
        assert operations[0]["error"] == "remote service rejected request"
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_interrupted_run_exposes_unresolved_side_effect_for_reconciliation(tmp_path):
    engine = await make_engine(tmp_path, "operation-interrupted.db")
    try:
        session = await engine.get_or_create_session(user_id="u1")
        run = await session.start_run()
        await run.tracker.start_operation(
            "payment-100", "CHARGE_PAYMENT", payload={"amount": 100}
        )
        await run.interrupt()

        unresolved = await run.navigator.list_unresolved_operations()
        assert len(unresolved) == 1
        assert unresolved[0]["operation_key"] == "payment-100"
        assert unresolved[0]["status"] == "RECONCILIATION_REQUIRED"
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_process_crash_after_external_side_effect_requires_reconciliation(tmp_path):
    """A child process exits abruptly after a side effect but before its outcome event."""
    import os
    import subprocess
    import sys

    database_path = tmp_path / "process-crash.db"
    database_url = f"sqlite+aiosqlite:///{database_path}"
    engine = await make_engine(tmp_path, "process-crash.db")
    session = await engine.get_or_create_session(user_id="u1")
    run = await session.start_run()
    session_id, run_id = session.id, run.id
    await engine.close()

    marker_path = tmp_path / "external-side-effect.marker"
    source_root = str(PROJECT_ROOT / "src")
    child_script = r'''
import asyncio
import os
import sys
from pathlib import Path
from agent_context import ContextEngine

async def main():
    database_url, session_id, run_id, marker_path = sys.argv[1:]
    engine = ContextEngine(database_url)
    await engine.initialize()
    session = await engine.get_or_create_session(user_id="u1", session_id=session_id)
    run = await session.get_run(run_id)
    await run.tracker.start_operation(
        "email-order-77", "SEND_ORDER_EMAIL", payload={"order_id": 77}
    )
    # Stand-in for an external side effect that has definitely happened.
    Path(marker_path).write_text("email sent", encoding="utf-8")
    # Simulate abrupt process death: no finally block, no outcome event, no close.
    os._exit(73)

asyncio.run(main())
'''
    env = os.environ.copy()
    env["PYTHONPATH"] = source_root + os.pathsep + env.get("PYTHONPATH", "")
    child = subprocess.run(
        [sys.executable, "-c", child_script, database_url, session_id, run_id, str(marker_path)],
        env=env, capture_output=True, text=True, timeout=30,
    )
    assert child.returncode == 73, child.stderr
    assert marker_path.read_text(encoding="utf-8") == "email sent"

    recovered_engine = ContextEngine(database_url)
    await recovered_engine.initialize()
    try:
        async with recovered_engine.database.session_factory() as db:
            await db.execute(
                text("UPDATE runs SET heartbeat_at = :old WHERE id = :run_id"),
                {"old": datetime.now(timezone.utc) - timedelta(hours=2), "run_id": run_id},
            )
            await db.commit()
        recovered = await recovered_engine.recover_stale_runs(stale_after=60)
        assert len(recovered) == 1
        recovered_session = await recovered_engine.get_or_create_session(
            user_id="u1", session_id=session_id
        )
        recovered_run = await recovered_session.get_run(run_id)
        unresolved = await recovered_run.navigator.list_unresolved_operations()
        assert len(unresolved) == 1
        assert unresolved[0]["operation_key"] == "email-order-77"
        assert unresolved[0]["status"] == "RECONCILIATION_REQUIRED"
        assert unresolved[0]["operation_type"] == "SEND_ORDER_EMAIL"
    finally:
        await recovered_engine.close()


@pytest.mark.asyncio
async def test_explicit_run_terminal_transition_interrupts_running_nodes(tmp_path):
    engine = await make_engine(tmp_path, "terminal-node-convergence.db")
    try:
        session = await engine.get_or_create_session(user_id="u1")
        run = await session.start_run()
        node = await run.tracker.add_node(
            node_type="LongTask", status=NodeStatus.RUNNING,
        )

        await run.cancel()

        saved_node = await run.navigator.get_node(node["id"])
        assert saved_node["status"] == "INTERRUPTED"
        assert await run.navigator.list_nodes(status="RUNNING") == []
        assert (await run.navigator.get_trajectory())["events"][-1]["event_type"] == "RUN_CANCELLED"
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_stale_recovery_isolates_one_run_failure(tmp_path):
    engine = await make_engine(tmp_path, "stale-isolation.db")
    try:
        session = await engine.get_or_create_session(user_id="u1")
        first = await session.start_run()
        second = await session.start_run()
        stale_now = datetime.now(timezone.utc) + timedelta(hours=1)
        async with engine.database.session_factory() as db:
            await db.execute(
                text("UPDATE runs SET heartbeat_at = :stale"),
                {"stale": stale_now - timedelta(hours=2)},
            )
            await db.execute(text(
                f"CREATE TRIGGER fail_first_run_event BEFORE INSERT ON events "
                f"WHEN NEW.run_id = '{first.id}' BEGIN SELECT RAISE(ABORT, 'forced run failure'); END;"
            ))
            await db.commit()

        recovered = await engine.recover_stale_runs(stale_after=60, now=stale_now)
        assert [item["run_id"] for item in recovered] == [second.id]
        async with engine.database.session_factory() as db:
            from agent_context.persistence.models import RunORM
            first_row = await db.get(RunORM, first.id)
            second_row = await db.get(RunORM, second.id)
            assert first_row.status == "RUNNING"
            assert second_row.status == "INTERRUPTED"
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_recovery_normalizes_naive_and_offset_datetimes_to_utc(tmp_path):
    engine = await make_engine(tmp_path, "stale-timezones.db")
    try:
        session = await engine.get_or_create_session(user_id="u1")
        run = await session.start_run()
        naive_now = datetime(2026, 12, 25, 12, 0, 0)
        async with engine.database.session_factory() as db:
            await db.execute(
                text("UPDATE runs SET heartbeat_at = :stale WHERE id = :run_id"),
                {"stale": datetime(2026, 12, 25, 9, 0, 0), "run_id": run.id},
            )
            await db.commit()
        recovered = await engine.recover_stale_runs(stale_after=60, now=naive_now)
        assert len(recovered) == 1 and recovered[0]["run_id"] == run.id

        with pytest.raises(ValueError, match="finite"):
            await engine.recover_stale_runs(stale_after=float("inf"))
        with pytest.raises(TypeError, match="number"):
            await engine.recover_stale_runs(stale_after=True)
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_public_input_validation_and_duplicate_edges(tmp_path):
    engine = await make_engine(tmp_path, "input-edge-validation.db")
    try:
        with pytest.raises(ValueError, match="user_id"):
            await engine.get_or_create_session(user_id="   ")
        with pytest.raises(ValueError, match="agent_id"):
            await engine.get_or_create_session(user_id="u1", agent_id="x" * 101)

        session = await engine.get_or_create_session(user_id="u1")
        run = await session.start_run()
        with pytest.raises(ValueError, match="node_type"):
            await run.tracker.add_node(node_type=" ")
        with pytest.raises(ValueError, match="name"):
            await run.tracker.add_node(node_type="Task", name="x" * 256)

        source = await run.tracker.add_node(node_type="Source")
        target = await run.tracker.add_node(node_type="Target")
        edge = await run.tracker.add_edge(
            source_node_id=source["id"], target_node_id=target["id"]
        )
        before = await run.navigator.list_events()
        with pytest.raises(DuplicateEdgeError):
            await run.tracker.add_edge(
                source_node_id=source["id"], target_node_id=target["id"]
            )
        after = await run.navigator.list_events()
        assert len(after) == len(before)
        with pytest.raises(DuplicatePredecessorError):
            await run.tracker.add_node(
                node_type="DuplicatePredecessors",
                predecessors=[source["id"], source["id"]],
            )
        assert edge["source_node_id"] == source["id"]
    finally:
        await engine.close()
