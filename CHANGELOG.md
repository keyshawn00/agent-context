# Changelog

## 0.4.2 - PostgreSQL concurrency and transaction verification
- Expanded opt-in PostgreSQL integration coverage for concurrent event sequencing and idempotent writes.
- Added PostgreSQL checks for idempotency conflicts, concurrent terminal Run transitions, and atomic rollback across Node/Edge/Event writes.
- Added connection-pool release and engine-restart persistence checks.
- No ORM schema change or new migration in this release.


## 0.4.1 - SQLite in-memory URL compatibility fix
- Preserve the literal `:memory:` database token when normalizing SQLAlchemy URLs.
- Add a regression test for SQLite in-memory URL normalization.

## 0.4.0 - M2.3.1 PostgreSQL connectivity foundation
- Added optional `postgres` extra with the asyncpg driver.
- Added PostgreSQL URL normalization and configurable SQLAlchemy connection-pool settings.
- Kept SQLite as the default and preserved its dialect-specific connection behavior.
- Added `AGENT_CONTEXT_DATABASE_URL` override for Alembic migrations so credentials and deployment URLs stay outside `alembic.ini`.
- Included Alembic migration scripts and configuration in the built wheel so installed distributions can initialize their schema.
- No ORM schema change or new migration in this release.


## 0.3.7 - M2.2.4 fault-injection and side-effect reconciliation
- Added a durable side-effect operation journal using append-only events: `start_operation`, `complete_operation`, and `fail_operation`.
- Added `Navigator.list_operations()` and `list_unresolved_operations()` to distinguish completed, failed, in-progress, and reconciliation-required operations.
- Added an abrupt child-process termination test for the crash window after an external side effect but before its outcome event.
- No database schema change; the existing event log and idempotency keys are reused.
- The SDK never retries or compensates an external operation automatically; applications must reconcile using their business idempotency key.


## 0.3.6
- Added per-Run event idempotency keys with canonical payload fingerprints.
- Repeated identical event submissions return the original event; conflicting reuse is rejected.
- Added deterministic, side-effect-free event folding through `Navigator.replay_events`.
- Added event sequence continuity validation and `EventReplayError`.
- Added Alembic migration `0003_event_idempotency`.


## 0.3.5 - M2.2.2 checkpoint persistence

- Added `run.checkpoint.save/get/latest/list` APIs for immutable JSON execution snapshots.
- Checkpoints capture the event-sequence boundary and current Run frontier in the same transaction.
- Added `run.checkpoint.resume_context()` to return a checkpoint and subsequent events for application-managed recovery.
- Loading a checkpoint does not automatically resume graph execution or replay side-effecting operations.
- No database schema change; the existing checkpoints table is used.

## 0.3.4 - M2.2.1 stale-run detection

- Added Run heartbeat timestamps and `AgentRun.heartbeat()`.
- Added opt-in `ContextEngine.recover_stale_runs()` with atomic stale-run claiming.
- Recovery marks active nodes and the Run as `INTERRUPTED` and appends ordered events.
- Added Alembic migration `0002_run_heartbeat` and recovery/heartbeat tests.
- Recovery does not automatically resume or replay business operations.


## 0.3.3
- Added managed async Tracker node context manager and NodeHandle lifecycle API.
- Added payload patching that preserves unrelated fields.
- Added custom append-only event recording.
- Added Navigator node lookup/listing and event filtering/pagination.
- Kept legacy add_node/update_node/get_trajectory APIs compatible.


## 0.3.2 - Human-readable execution reports

- Added dependency-free `build_execution_report` and `format_execution_report` helpers.
- Updated the LangGraph Text2SQL demo to print a concise execution report and query rows instead of dumping the full trajectory JSON.
- Kept `Navigator.get_trajectory()` unchanged for callers that need the complete persisted data.
- Added focused reporting tests.


## 0.3.1 - SQL schema validation and callback metadata

- Validate SQL table and column references against retrieved schema using SQLGlot.
- Route unknown-column validation failures through the existing bounded SQL repair loop.
- Include `content_captured` on every LangChain callback span; default remains false.
- Avoid registering a duplicate Context callback handler when one is already supplied.
- Document the distinction between LangGraph workflow nodes and LangChain LLM/Tool spans.

## 0.3.0 - LangGraph and LangChain integration foundation

- Added optional `integrations` dependencies for LangGraph and LangChain Core.
- Added `ContextGraphRecorder` to persist LangGraph node lifecycle and sequential lineage.
- Added async `ContextCallbackHandler` for LLM and Tool lifecycle recording, with content capture disabled by default.
- Added provider-neutral Text2SQL StateGraph with schema retrieval, SQL generation, validation, bounded repair loop and execution.
- Added `run_text2sql` helper to close the Context Run as COMPLETED, FAILED or INTERRUPTED.
- Added a runnable SQLite demo that demonstrates SQL repair and trajectory recording.
- Added optional integration tests for graph routing and Context persistence.

## 0.2.0 - M1 core reliability

- Added atomic event sequence allocation and terminal Run transitions.
- Added transaction, concurrency, cycle, restart and migration consistency tests.

## 0.3.4 - M2.2.1 stale-run detection

- Added Run heartbeat timestamps and `AgentRun.heartbeat()`.
- Added opt-in `ContextEngine.recover_stale_runs()` with atomic stale-run claiming.
- Recovery marks active nodes and the Run as `INTERRUPTED` and appends ordered events.
- Added Alembic migration `0002_run_heartbeat` and recovery/heartbeat tests.
- Recovery does not automatically resume or replay business operations.

## 0.5.0 - 2026-12-24

### Added
- Immutable `ContextConfig` with typed environment-variable loading and immediate validation.
- Environment configuration for SQL echo and PostgreSQL connection-pool settings.
- Idempotent `ContextEngine.initialize()` and `close()` lifecycle methods.
- Async context-manager support for automatic initialization and pool disposal.
- Lifecycle state properties (`is_initialized`, `is_closed`) and SDK lifecycle logging.
- Tests for environment parsing, configuration validation, idempotent lifecycle, reinitialization, and exception-safe context-manager cleanup.

### Changed
- `ContextEngine` retains its existing constructor API while accepting a `ContextConfig` object.
- README quick-start now demonstrates context-manager lifecycle management.

### Compatibility
- No database schema changes or Alembic migrations.
- No changes to Tracker, Navigator, Run, Session, event, or persistence APIs.
