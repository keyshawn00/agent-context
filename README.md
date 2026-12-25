# Agent Context SDK

An async-first execution-context and trajectory store for agent applications.
The SDK records **sessions, runs, nodes, edges, events and checkpoints**. An Artifact
ORM model exists as a reserved schema element, but this release does not expose a public
Artifact management API or include Artifacts in trajectory queries. The SDK does not plan
tasks, call LLMs, choose tools, or execute SQL on behalf of an agent.


### Reliability behavior (v0.6.0)

- `recover_stale_runs()` isolates failures per candidate Run. A failed recovery is logged and
  does not prevent later candidates from being processed; only successfully committed Runs
  are returned.
- Recovery timestamps are normalized to aware UTC. Naive `now` values are interpreted as UTC for
  backward compatibility; aware values are converted to UTC.
- Public identifiers and bounded text fields are validated before persistence.
- Duplicate persisted edges raise `DuplicateEdgeError`; duplicate IDs in one `predecessors`
  argument raise `DuplicatePredecessorError`. Both are SDK-level `ValueError` subclasses.
- v0.6.0 does not change the database schema and requires no new Alembic migration.

## Architecture

The recommended Text2SQL composition is:

- **LangGraph**: workflow orchestration (state, nodes, conditional edges, repair loops).
- **LangChain**: model, prompt and tool integrations (provider packages are selected by the application).
- **Agent Context SDK**: durable execution history, business-semantic nodes, events and trajectory queries.

LangGraph's checkpoint store and Agent Context's database are deliberately separate:
LangGraph checkpoints are for resuming workflow state; Agent Context is for querying
business execution history and persisted trajectory data. Do not treat either store as
a replacement for the other.

## Requirements

- Python 3.11+
- SQLite for local development (via `aiosqlite`)
- PostgreSQL for production deployments (optional `asyncpg` driver)

## Install (Windows PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev,integrations]"
```

The `integrations` extra installs `langgraph`, `langchain` and SQLGlot for
schema-aware SQL parsing. It does not select an LLM vendor. Install the provider package your application uses (for example,
`langchain-openai`) separately. For a production PostgreSQL deployment that does not
need the development/test dependencies, install `.[postgres,migrations]` instead.

If PowerShell blocks activation, run this in the current terminal only:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

## Database migration

Run once for each database from the project root:

```powershell
alembic upgrade head
```

`ContextEngine.initialize()` configures the async database connection; it deliberately
does not create or silently upgrade tables. Schema changes remain explicit and versioned.

For PostgreSQL, install the optional driver and set the same database URL for the
migration command and application process. In PowerShell:

```powershell
python -m pip install -e ".[dev,integrations,postgres]"
$env:AGENT_CONTEXT_DATABASE_URL = "postgresql+asyncpg://USER:PASSWORD@HOST:5432/agent_context"
alembic upgrade head
```

Keep credentials in environment variables or a secrets manager; do not commit them
into `alembic.ini` or source control. `AGENT_CONTEXT_DATABASE_URL` overrides the local
SQLite URL in `alembic.ini` and is also used by `ContextEngine()` when no explicit URL
is passed.

### SDK configuration (v0.5.0+)

Configuration can be supplied as an immutable `ContextConfig` object or through
`AGENT_CONTEXT_*` environment variables. Explicit keyword arguments to
`ContextConfig.from_env()` override environment values.

| Environment variable | Default | Meaning |
|---|---:|---|
| `AGENT_CONTEXT_DATABASE_URL` | `sqlite+aiosqlite:///./agent_context.db` | SQLAlchemy async database URL |
| `AGENT_CONTEXT_ECHO` | `false` | Enable SQLAlchemy SQL logging |
| `AGENT_CONTEXT_POOL_SIZE` | `5` | PostgreSQL base connection pool size |
| `AGENT_CONTEXT_MAX_OVERFLOW` | `10` | PostgreSQL overflow connections (`-1` means unlimited) |
| `AGENT_CONTEXT_POOL_TIMEOUT` | `30` | Seconds to wait for a pooled connection |
| `AGENT_CONTEXT_POOL_RECYCLE` | `1800` | Recycle connections after this many seconds (`-1` disables it) |
| `AGENT_CONTEXT_POOL_PRE_PING` | `true` | Check pooled connections before use |

Boolean values accept `true/false`, `1/0`, `yes/no`, and `on/off`. Invalid values
and invalid pool ranges raise `ValueError` immediately, rather than failing later
when the application starts handling requests.

```python
from agent_context import ContextConfig, ContextEngine

config = ContextConfig.from_env(pool_size=10, max_overflow=20)
engine = ContextEngine(config=config)
```

The original constructor remains supported:
`ContextEngine(database_url, pool_size=10, max_overflow=20)`.
Do not pass `config` together with individual database options.

When using the installed wheel rather than a source checkout, the migration files and
configuration are included in the package. Resolve the packaged config and pass it to
Alembic:

```powershell
$alembicConfig = python -c "from pathlib import Path; import agent_context; print(Path(agent_context.__file__).with_name('alembic.ini'))"
alembic -c $alembicConfig upgrade head
```

## Quick start: Context SDK

```python
import asyncio
from agent_context import ContextEngine

async def main():
    async with ContextEngine("sqlite+aiosqlite:///./agent_context.db") as engine:
        session = await engine.get_or_create_session(
            user_id="user-001", session_id="conversation-001", agent_id="text2sql"
        )
        run = await session.start_run(input_text="Show the top 10 customers")
        question = await run.tracker.add_node(
            node_type="Question", payload={"text": "Show the top 10 customers"}
        )
        await run.tracker.add_node(
            node_type="SQLDraft", payload={"sql": "SELECT ..."},
            predecessors=[question["id"]],
        )
        await run.complete(output={"answer": "Query completed"})
        print(await run.navigator.get_trajectory())

asyncio.run(main())
```


### PostgreSQL connection pool

The application can use PostgreSQL without changing Tracker, Navigator, Run or Session
calls:

```python
engine = ContextEngine(
    "postgresql+asyncpg://USER:PASSWORD@HOST:5432/agent_context",
    pool_size=10,
    max_overflow=20,
    pool_timeout=30,
    pool_recycle=1800,
    pool_pre_ping=True,
)
```

`pool_size`, `max_overflow`, `pool_timeout` and `pool_recycle` configure SQLAlchemy's
connection pool for PostgreSQL. They are ignored for SQLite, which retains its
SQLite-specific pool implementation. The SDK does not create the PostgreSQL database
itself; provision the database and credentials before applying Alembic migrations.

### Engine lifecycle

`initialize()` and `close()` are idempotent. The engine can also be used as an
async context manager, which guarantees pool disposal when the block exits,
even if application code raises an exception:

```python
async with ContextEngine() as engine:
    session = await engine.get_or_create_session(user_id="user-001")
    # use the SDK
```

For long-running services, create one `ContextEngine` per application process,
initialize it during application startup, and close it during application
shutdown. Do not create and dispose an engine for every request. If an engine
is closed intentionally and later reused, call `initialize()` again first.
The SDK logs initialization/disposal failures with the `agent_context` logger
and re-raises the original exception; it does not silently hide database errors.

## Tracker and Navigator APIs (v0.3.3+)

For application code, `tracker.node(...)` provides a managed node lifecycle. The node is
created as `RUNNING`, marked `COMPLETED` on normal exit, and marked `FAILED` if the
block raises an exception. The original exception is always re-raised.

```python
async with run.tracker.node(
    "SQLDraft", name="generate_sql",
    input={"question": "Show top products"},
) as node:
    await node.set_output({"sql": "SELECT ..."})
    await node.update_payload({"model": "my-model"})

# Query a node and inspect its persisted state
saved_node = await run.navigator.get_node(node.id)

# Query nodes and events
running_nodes = await run.navigator.list_nodes(status="RUNNING")
recent_events = await run.navigator.list_events(after_sequence=10, limit=20)

# Append a domain-specific event (node_id is optional)
await run.tracker.record_event(
    "BUSINESS_VALIDATION_PASSED",
    node_id=node.id,
    payload={"rule": "read_only"},
)
```

`NodeHandle` exposes `id`, `set_input(value)`, `set_output(value)`,
`update_payload(patch)`, `complete()` and `fail(error)`. Payload setters preserve other
payload keys. `update_node(payload=...)` retains its legacy replace semantics; use
`patch_node_payload(...)` or the handle's `update_payload(...)` to merge top-level keys.
Calling `complete()` or `fail()` manually closes the handle; the context manager will not
perform a second terminal transition.

`Navigator.get_node()` returns `None` when the node is absent or belongs to another run.
`list_nodes()` supports `status`, `node_type`, `limit` and `offset`. `list_events()`
supports `event_type`, `node_id`, `after_sequence` and `limit`. Custom event writes use
the same atomic sequence allocation as other tracker writes and are rejected after the
Run becomes terminal.

### Public input validation and duplicate relationships (v0.6.0)

Public SDK write boundaries validate string types, reject blank/whitespace-only required
strings, enforce maximum lengths, and validate mapping and enum arguments before
persistence. `None` is treated as an empty mapping only for mapping parameters that
explicitly allow it. Important identifier limits include 36 characters for Session/Run/Node/
Edge/predecessor IDs; `user_id` is limited to 255 characters; `agent_id`, `node_type`,
`event_type` and `operation_type` are limited to 100 characters. Node `name` and operation/
idempotency keys are limited to 255 characters; operation failure error text is limited to
4,000 characters.

Duplicate relationship errors are distinct:

- `DuplicateEdgeError`: `add_edge()` is called for an Edge with the same Run, source Node,
  target Node and Edge type as an existing Edge. The SDK also translates a concurrent
  insert's integrity error when it confirms that this exact duplicate Edge now exists.
- `DuplicatePredecessorError`: `add_node(predecessors=[...])` contains the same predecessor
  ID more than once. This is rejected before the Node/Event write.

Both exceptions are exported from `agent_context` and inherit from `ValueError`. Other
integrity errors are not automatically rewritten as duplicate-Edge errors.

## LangGraph integration

The optional `ContextGraphRecorder` wraps LangGraph nodes. Each wrapped node is
recorded as a Context node, its status is updated on success/failure, and a
`depends_on` edge links it to the previous tracked graph node.

The State schema must include `context_last_node_id`. The built-in recorder models
sequential execution lineage. For fan-out/fan-in graphs, applications should provide
explicit predecessor semantics rather than relying on this sequential helper.

```python
from typing import TypedDict
from langgraph.graph import END, START, StateGraph
from agent_context.integrations.langgraph import ContextGraphRecorder

class State(TypedDict, total=False):
    question: str
    answer: str
    context_last_node_id: str | None

recorder = ContextGraphRecorder(run)

@recorder.wrap_node("answer_question", node_type="Answer")
async def answer_question(state: State):
    return {"answer": f"You asked: {state['question']}"}

graph = StateGraph(State)
graph.add_node("answer_question", answer_question)
graph.add_edge(START, "answer_question")
graph.add_edge("answer_question", END)
app = graph.compile()
result = await app.ainvoke({"question": "Hello", "context_last_node_id": None})
```

## Text2SQL graph example

A provider-neutral workflow is included. It does not hard-code an LLM vendor: the
application supplies schema retrieval, SQL generation, SQL repair and SQL execution
callables. These functions can call LangChain chat models/tools or any other service.

```powershell
python examples/text2sql_langgraph_demo.py
```

The demo intentionally generates an invalid column name once, routes through the
SQL repair loop, validates again, then executes a read-only SQLite query. It records
Question, SchemaContext, SQLDraft, SQLValidation, SQLRepair, SQLExecution and Answer
nodes in Agent Context.

For a real application, build the graph with `build_text2sql_graph(...)` and call
`run_text2sql(...)`. If a Context Run is supplied, graph nodes are recorded and the
run is marked COMPLETED, FAILED or INTERRUPTED. The runner also attaches the async LangChain
callback handler so LLM and Tool calls can be captured when those components are used.

### SQL safety note

The validator allows one SELECT/WITH statement, blocks common write/DDL operations,
uses SQLGlot AST validation (when installed) to distinguish SQL syntax from comments
and string literals, and checks referenced table/column names for straightforward
SELECT scopes. CTEs and nested SELECTs receive structural/read-only checks but currently
skip full cross-scope column resolution. `SELECT INTO` is rejected. The compact schema
notation used by the demo is `sales(product_name TEXT, amount REAL)`. This is not a
complete SQL authorization boundary. Production Text2SQL
must also use database-level read-only credentials, query timeouts, row limits and
table allowlists.

## LangChain callback adapter

`ContextCallbackHandler` records async LLM and Tool lifecycle spans as `LLMCall` and
`ToolCall` nodes. Every span includes a `content_captured` flag. By default it is
`false`, and prompts/tool inputs/outputs are not persisted. Set `capture_content=True`
only after reviewing data classification and retention requirements.

Graph recorder nodes (for example `SQLDraft` and `SQLExecution`) represent workflow
steps; callback nodes (`LLMCall` and `ToolCall`) represent lower-level model/tool
activity. They are intentionally different record types rather than duplicate
representations of the same graph node.

```python
from agent_context.integrations.langchain import ContextCallbackHandler

handler = ContextCallbackHandler(run, capture_content=False)
result = await chain.ainvoke(input_data, config={"callbacks": [handler]})
```

`run_text2sql(...)` attaches this handler automatically when `context_run` is passed.

## Database migrations

To create a new migration after changing ORM models:

```powershell
alembic revision --autogenerate -m "describe change"
alembic upgrade head
```

Review every autogenerated migration before applying it. `Base.metadata.create_all()`
is intentionally not used as a replacement for versioned schema migrations.

## Current scope and limitations

- One session can contain multiple runs.
- Edges are restricted to nodes within the same run.
- `depends_on` edges are checked for cycles.
- Events are append-only through the SDK API.
- Each tracker operation uses its own database transaction/session.
- Event sequence allocation and Run terminal transitions use atomic conditional
  updates on the Run row.
- A persisted Run can be reopened through `session.get_run(run_id)` after creating
  a new `ContextEngine` against the same database.
- The current ContextGraphRecorder provides sequential lineage. Arbitrary parallel
  graph branches need explicit predecessor IDs and branch-aware frontier handling.
- LangGraph checkpointers are supplied by the application and are not automatically
  mirrored into the Context SDK checkpoint table in this release.
- SQLite is appropriate for local development and tests, not a high-write multi-instance
  production deployment. Use PostgreSQL for that scenario.

## M1 validation and M2 integration tests

```powershell
python -m pytest -v
```

Core tests always run. The current repository does not yet include dedicated
automated tests for `ContextGraphRecorder`; its LangGraph adapter examples have
been smoke-tested manually. Install the optional `integrations` extra to use it.

### PostgreSQL integration tests (v0.4.2+)

The PostgreSQL suite is opt-in and uses a dedicated disposable database. It never drops
or truncates tables; each test writes uniquely named records. In PowerShell:

```powershell
python -m pip install -e ".[dev,integrations,postgres]"
$env:AGENT_CONTEXT_TEST_POSTGRES_URL = "postgresql+asyncpg://USER:PASSWORD@localhost:5432/agent_context_test"
python -m pytest tests/test_postgres_integration.py -v -s
```

The suite verifies migrations and lifecycle, concurrent event sequence allocation,
concurrent idempotency, conflicting idempotency keys, concurrent Run completion,
transaction rollback, connection-pool release, and persistence after recreating the
engine. Run the complete test suite with `python -m pytest -v` while the environment
variable is set to include PostgreSQL tests.

The v0.6.0-fix1 candidate was validated locally with Python 3.12: the complete suite
reported **76 passed, 3 warnings**, and the PostgreSQL integration module reported
**9 passed**. The 76-test complete-suite result already includes those 9 PostgreSQL
tests; do not add the two run counts together. The three warnings are Python 3.12
`sqlite3` default datetime-adapter deprecation warnings, not test failures.

### Human-readable execution reports

The raw trajectory API remains available for programmatic inspection:

```python
trajectory = await run.navigator.get_trajectory()
```

For a compact summary suitable for logs or terminal output, use the reporting
helpers (they perform no database I/O):

```python
from agent_context import build_execution_report, format_execution_report

report = build_execution_report(trajectory, result)
print(format_execution_report(report))
```

`build_execution_report` returns a JSON-serializable dictionary containing the
Run status, node/edge/event counts, SQL repair count, row count, final SQL,
answer, and ordered execution flow. Repeated node types are preserved because
they may represent repair or retry loops.

## Stale Run detection and interruption recovery (v0.3.4)

A process can disappear while a Run is still persisted as `RUNNING`. The SDK now
supports explicit liveness heartbeats and an opt-in stale-run recovery sweep:

```python
# For long-running work, refresh liveness periodically (e.g. every 15 seconds).
await run.heartbeat()

# A supervisor/maintenance process may periodically scan for abandoned Runs.
recovered = await engine.recover_stale_runs(stale_after=60 * 60)
```

`recover_stale_runs` transitions stale `RUNNING` Runs to `INTERRUPTED`, marks their
`RUNNING` Nodes as `INTERRUPTED`, and appends corresponding events in one transaction
per Run. Candidate Runs are processed independently: a failure while recovering one
Run is logged and does not prevent later candidates from being processed. Only Runs
whose recovery transaction commits successfully are returned. A conditional database
update prevents a concurrent heartbeat or another recovery worker from claiming the
same Run. Repeating the sweep does not create duplicate terminal events.

Recovery timestamps are normalized to aware UTC. A naive `now` argument is interpreted
as UTC for backward compatibility; an aware datetime is converted to UTC. `stale_after`
must be a finite positive number of seconds or a positive `timedelta`; when supplied,
`limit` must be an integer greater than or equal to 1. `limit` caps the number of candidates
selected for a sweep, not the number successfully recovered.

**Important operational rule:** heartbeat must be refreshed more frequently than the
configured `stale_after` threshold. Tracker writes refresh it automatically, but long
external calls need explicit periodic heartbeats. Recovery is deliberately opt-in; do
not run it with an aggressive timeout or against workers that do not heartbeat. This release
records interruption but does not automatically resume or replay a Run. Resume from
Checkpoint and replay policies are subsequent M2.2 work. A recovered Run is terminal;
start a new Run when the application decides how to safely continue business work.

Schema update for this release:

```powershell
alembic upgrade head
```

This adds `runs.heartbeat_at` and its lookup index. Existing Run rows remain readable;
legacy rows without a heartbeat use `started_at` (or `created_at`) for stale detection.

## Checkpoint snapshots (v0.3.5)

A Run can persist an application-owned JSON snapshot at an event-sequence boundary:

```python
checkpoint = await run.checkpoint.save(
    state_snapshot={"messages": messages, "current_step": "schema_loaded"},
    graph_snapshot={"graph_version": 1},  # optional metadata
)

latest = await run.checkpoint.latest()
resume_context = await run.checkpoint.resume_context(latest["id"])

# resume_context contains:
# - checkpoint: the saved state/frontier/event boundary
# - events_after_checkpoint: persisted events with sequence > checkpoint.event_sequence
```

`get(checkpoint_id)` and `list(limit=..., offset=...)` are also available. Checkpoint
payloads must be JSON-serializable dictionaries. Saving is allowed while the Run is
`RUNNING`; the checkpoint boundary defaults to the Run's current `last_event_seq`.
An explicit earlier boundary can be supplied, but a future sequence is rejected.

**Important:** checkpoint loading is data retrieval, not automatic Agent resumption.
The application is responsible for reconstructing its LangGraph/application state and
for deciding whether an operation that was in progress at interruption is safe to
continue. The SDK does not replay node functions, LLM calls, SQL statements, or tools.
The existing `checkpoints` table is reused, so this release does not require a new
Alembic migration.


## Event idempotency and replay (v0.3.6)

Custom events can be made idempotent within a Run by supplying an `idempotency_key`.
Reusing the same key with the same event type, node, and payload returns the original
event. Reusing it with different content raises `ValueError`. This deduplicates the
Context event write only; it does not provide exactly-once execution for external side
effects such as SQL, payments, or messages.

```python
event = await run.tracker.record_event(
    "SQL_EXECUTION_RECORDED",
    payload={"row_count": 5},
    idempotency_key="sql-execution-attempt-001",
)
```

A caller may rebuild application-owned state by folding events through a synchronous,
deterministic, side-effect-free reducer:

```python
def reducer(state, event):
    if event["event_type"] == "COUNTER_INCREMENTED":
        return state + event["payload"]["amount"]
    return state

replayed = await run.navigator.replay_events(
    initial_state=0, reducer=reducer, after_sequence=0
)
restored_state = replayed["state"]
```

Replay validates that the persisted event sequence is contiguous before invoking the
reducer. It never invokes Agent nodes, tools, SQL, or external services. Reducers must
not perform side effects. For checkpoint recovery, pass the checkpoint's
`event_sequence` as `after_sequence` and use the corresponding checkpoint state as
`initial_state`.


## Side-effect journal and crash reconciliation (v0.3.7)

For an external operation that cannot share a database transaction with the Context
SDK, persist an intent **before** invoking the external system. Then record the known
outcome after the external call returns:

```python
await run.tracker.start_operation(
    "payment-order-42",
    "CHARGE_PAYMENT",
    payload={"order_id": 42, "amount": 100},
)

# Invoke the payment provider here. Pass its own idempotency key too, if supported.
provider_result = await payment_provider.charge(
    order_id=42,
    idempotency_key="payment-order-42",
)

await run.tracker.complete_operation(
    "payment-order-42",
    result={"provider_transaction_id": provider_result.id},
)
```

If the provider call is known to have failed, record it with
`run.tracker.fail_operation(operation_key, error=...)`. Repeating a start or terminal
record with the same content is idempotent within the Run. A conflicting reuse of the
same operation key is rejected.

After a process crash, inspect the journal:

```python
operations = await run.navigator.list_operations()
unresolved = await run.navigator.list_unresolved_operations()
```

An operation with a start event but no terminal event is reported as
`RECONCILIATION_REQUIRED` after its Run becomes terminal/interrupted. This means the
external outcome is **unknown**: the side effect may have happened, or it may not
have happened. The SDK does not retry, compensate, or query the external provider.
The application must reconcile using a provider-side idempotency key, transaction
lookup, or another business-specific mechanism before deciding what to do next.

This closes the observability gap between "intent persisted" and "outcome persisted";
it does not create a distributed transaction or guarantee exactly-once execution.
No database migration is required because the journal is stored in the existing event
stream.
