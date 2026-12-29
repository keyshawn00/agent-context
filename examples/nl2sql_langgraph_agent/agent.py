# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
# http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
# ============================================================================
"""Reference NL2SQL/Text2SQL LangGraph agent with agent-context recording.

This is a **runnable, LLM-free** reference implementation showing how an
external Python LangGraph NL2SQL agent (the shape used by our own agent team)
should wire the mirrored DataAgent context capabilities:

* one ``Context`` per user/session/run (``ContextFactory`` four-tuple);
* a Query root registered by ``NL2SQLContextRecorder.create``;
* every LangGraph stage recorded as a ``triggers`` Action node through the
  ``@record_graph_stage`` decorator (or explicit ``recorder.record_action``);
* a rich ``sql_trace`` Action node persisting generated/repaired SQL and rows;
* a final Response node carrying the final SQL;
* ``persist_to_json`` happens inside ``recorder.finish`` -> Run0_Sub0.json.

Run from the repository root with the extraction virtualenv::

    ./.venv-extract/Scripts/python examples/nl2sql_langgraph_agent/agent.py

The trajectory is written to ``./nl2sql_demo_workspace/.context/Run0_Sub0.json``.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from agent_context.agents.nl2sql.context_recorder import NL2SQLContextRecorder
from agent_context.core.context.context import ContextFactory, ContextInitOptions
from agent_context.integrations.langgraph_nl2sql import record_graph_stage

USER_ID = "reference-user"
SESSION_ID = "nl2sql-langgraph-reference"
RUN_ID = 0
SUB_ID = 0

WORKSPACE = Path.cwd() / "nl2sql_demo_workspace"
SALES_DB = WORKSPACE / "sales.db"


class NL2SQLState(TypedDict, total=False):
    question: str
    schema: str
    sql: str
    is_valid: bool
    validation_error: str
    repair_attempts: int
    rows: list[dict[str, Any]]


def prepare_sales_db() -> None:
    WORKSPACE.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(SALES_DB) as conn:
        conn.execute("DROP TABLE IF EXISTS sales")
        conn.execute(
            "CREATE TABLE sales (product_name TEXT NOT NULL, sale_date TEXT NOT NULL, amount REAL NOT NULL)"
        )
        conn.executemany(
            "INSERT INTO sales(product_name, sale_date, amount) VALUES (?, ?, ?)",
            [
                ("Keyboard", "2026-12-23", 1200),
                ("Monitor", "2026-12-23", 5200),
                ("Mouse", "2026-12-23", 800),
                ("Laptop", "2026-12-23", 9800),
                ("Dock", "2026-12-23", 2100),
            ],
        )


@record_graph_stage("perceptor")
def perceptor(state: NL2SQLState) -> dict[str, Any]:
    """Retrieve the schema (scripted stand-in for schema retrieval)."""
    return {"schema": "sales(product_name TEXT, sale_date TEXT, amount REAL)"}


@record_graph_stage("generator")
def generator(state: NL2SQLState) -> dict[str, Any]:
    """Deliberately generate a wrong column name to demonstrate the repair loop."""
    bad_sql = (
        "SELECT product, SUM(amount) AS total FROM sales "
        "WHERE sale_date = '2026-12-23' GROUP BY product ORDER BY total DESC LIMIT 5"
    )
    return {"sql": bad_sql, "repair_attempts": 0}


@record_graph_stage("validator")
def validator(state: NL2SQLState) -> dict[str, Any]:
    """Tiny deterministic validator: flags the unknown ``product`` column."""
    sql = state.get("sql", "")
    if "SELECT product," in sql or " product " in sql:
        return {"is_valid": False, "validation_error": "no such column: product"}
    return {"is_valid": True, "validation_error": ""}


@record_graph_stage("reflector")
def reflector(state: NL2SQLState) -> dict[str, Any]:
    """Repair the SQL using the validation error (scripted reflector)."""
    repaired = (
        "SELECT product_name, SUM(amount) AS total FROM sales "
        "WHERE sale_date = '2026-12-23' GROUP BY product_name ORDER BY total DESC LIMIT 5"
    )
    return {"sql": repaired, "repair_attempts": state.get("repair_attempts", 0) + 1}


@record_graph_stage("executor")
def executor(state: NL2SQLState) -> dict[str, Any]:
    """Execute through a read-only SQLite URI as an extra safety boundary."""
    uri = f"file:{SALES_DB.as_posix()}?mode=ro"
    with sqlite3.connect(uri, uri=True) as conn:
        conn.row_factory = sqlite3.Row
        rows = [dict(row) for row in conn.execute(state["sql"]).fetchall()]
    return {"rows": rows}


def route_after_validation(state: NL2SQLState) -> str:
    if state.get("is_valid"):
        return "executor"
    if state.get("repair_attempts", 0) < 2:
        return "reflector"
    return END  # a real agent would route to a validation_failed node


def build_graph():
    graph = StateGraph(NL2SQLState)
    graph.add_node("perceptor", perceptor)
    graph.add_node("generator", generator)
    graph.add_node("validator", validator)
    graph.add_node("reflector", reflector)
    graph.add_node("executor", executor)

    graph.add_edge(START, "perceptor")
    graph.add_edge("perceptor", "generator")
    graph.add_edge("generator", "validator")
    graph.add_conditional_edges(
        "validator",
        route_after_validation,
        {"reflector": "reflector", "executor": "executor", END: END},
    )
    graph.add_edge("reflector", "validator")
    graph.add_edge("executor", END)
    return graph.compile()


def main() -> None:
    prepare_sales_db()

    options = ContextInitOptions(workspace=str(WORKSPACE), config={})
    # create() registers the Query root in the shared Context.
    recorder = NL2SQLContextRecorder.create(
        state={
            "workspace": str(WORKSPACE),
            "user_id": USER_ID,
            "session_id": SESSION_ID,
            "run_id": RUN_ID,
            "sub_id": SUB_ID,
        },
        question="查询 2026-12-23 销售额最高的 5 个商品",
        session_id=SESSION_ID,
        config={},
        config_manager=None,
    )
    assert recorder is not None
    token = recorder.bind()

    graph = build_graph()
    try:
        final_state = graph.invoke({"question": "查询 2026-12-23 销售额最高的 5 个商品"})

        # Rich payload node: persist the SQL/repair/result trace explicitly.
        ctx = ContextFactory.get_context(
            user_id=USER_ID, session_id=SESSION_ID, run_id=RUN_ID, sub_id=SUB_ID
        )
        ctx.register_node(
            node_type="Action",
            description="SQL generation/repair/execution trace",
            predecessor_node=list(ctx.state.current_pt),
            edge_type="produces",
            action="sql_trace",
            params={
                "final_sql": final_state.get("sql"),
                "repair_attempts": final_state.get("repair_attempts"),
                "validation_error_seen": "no such column: product",
            },
            output={"rows": final_state.get("rows"), "row_count": len(final_state.get("rows") or [])},
            success=True,
        )

        # finish() registers the Response(final SQL) and calls persist_to_json().
        recorder.finish(final_state=final_state, completed=True)
    finally:
        NL2SQLContextRecorder.reset(token)

    snapshot = WORKSPACE / ".context" / f"Run{RUN_ID}_Sub{SUB_ID}.json"
    print("NL2SQL reference agent finished.")
    print("Trajectory snapshot:", snapshot)
    print("Final SQL:", final_state.get("sql"))
    print("Rows:")
    for row in final_state.get("rows", []):
        print("  ", row)


if __name__ == "__main__":
    main()
