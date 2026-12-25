"""A small, provider-neutral Text2SQL workflow built with LangGraph.

The application supplies schema retrieval, SQL generation/repair and execution
functions. This module owns orchestration, validation routing and optional
Agent Context recording; it does not call a specific LLM provider.
"""
from __future__ import annotations

import asyncio
import inspect
import logging
from typing import Any, Callable, TypedDict

from .langgraph import END, START, ContextGraphRecorder, StateGraph
from .sql_validation import validate_read_query


class Text2SQLState(TypedDict, total=False):
    question: str
    normalized_question: str
    schema: str
    sql: str
    is_valid: bool
    validation_error: str
    repair_attempts: int
    rows: list[dict[str, Any]]
    answer: str
    context_last_node_id: str | None


logger = logging.getLogger(__name__)


class SQLValidationError(ValueError):
    """Raised when SQL remains invalid after the configured repair attempts."""


async def _invoke(function: Callable, *args: Any) -> Any:
    result = function(*args)
    if inspect.isawaitable(result):
        return await result
    return result



def build_text2sql_graph(
    *,
    schema_provider: Callable[[str], Any],
    sql_generator: Callable[[str, str], Any],
    sql_repairer: Callable[[str, str, str], Any],
    sql_executor: Callable[[str], Any],
    context_run=None,
    max_repairs: int = 2,
    checkpointer=None,
):
    """Build a compiled async Text2SQL graph.

    Provider callables may be synchronous or asynchronous. Signatures:
      * schema_provider(question) -> schema text
      * sql_generator(question, schema) -> SQL string
      * sql_repairer(sql, validation_error, schema) -> repaired SQL string
      * sql_executor(sql) -> list[dict] (or another JSON-serializable result)

    If ``context_run`` is provided, each graph node is recorded in that Run.
    The graph State schema includes ``context_last_node_id`` for sequential
    lineage. Pass a LangGraph checkpointer separately; it is not the Context SDK
    database and has a distinct responsibility.
    """
    if max_repairs < 0:
        raise ValueError("max_repairs must be >= 0")

    recorder = ContextGraphRecorder(context_run) if context_run is not None else None

    def tracked(name: str, node_type: str):
        return recorder.wrap_node(name, node_type=node_type) if recorder else (lambda fn: fn)

    @tracked("understand_question", "Question")
    async def understand_question(state: Text2SQLState) -> dict:
        question = state["question"].strip()
        if not question:
            raise ValueError("Question cannot be empty")
        return {"normalized_question": question, "repair_attempts": 0}

    @tracked("retrieve_schema", "SchemaContext")
    async def retrieve_schema(state: Text2SQLState) -> dict:
        schema = await _invoke(schema_provider, state["normalized_question"])
        return {"schema": str(schema)}

    @tracked("generate_sql", "SQLDraft")
    async def generate_sql(state: Text2SQLState) -> dict:
        sql = await _invoke(sql_generator, state["normalized_question"], state["schema"])
        return {"sql": str(sql)}

    @tracked("validate_sql", "SQLValidation")
    async def validate_sql(state: Text2SQLState) -> dict:
        valid, error = validate_read_query(state["sql"], schema=state.get("schema"))
        return {"is_valid": valid, "validation_error": error or ""}

    @tracked("repair_sql", "SQLRepair")
    async def repair_sql(state: Text2SQLState) -> dict:
        repaired = await _invoke(
            sql_repairer, state["sql"], state["validation_error"], state["schema"]
        )
        return {
            "sql": str(repaired),
            "repair_attempts": state.get("repair_attempts", 0) + 1,
        }

    @tracked("execute_sql", "SQLExecution")
    async def execute_sql(state: Text2SQLState) -> dict:
        rows = await _invoke(sql_executor, state["sql"])
        return {"rows": rows}

    @tracked("format_answer", "Answer")
    async def format_answer(state: Text2SQLState) -> dict:
        return {"answer": f"Query returned {len(state.get('rows') or [])} row(s)."}

    @tracked("validation_failed", "SQLValidationFailure")
    async def validation_failed(state: Text2SQLState) -> dict:
        raise SQLValidationError(
            f"SQL remained invalid after {state.get('repair_attempts', 0)} repair(s): "
            f"{state.get('validation_error', 'unknown validation error')}"
        )

    def route_after_validation(state: Text2SQLState) -> str:
        if state.get("is_valid"):
            return "execute_sql"
        if state.get("repair_attempts", 0) < max_repairs:
            return "repair_sql"
        return "validation_failed"

    graph = StateGraph(Text2SQLState)
    graph.add_node("understand_question", understand_question)
    graph.add_node("retrieve_schema", retrieve_schema)
    graph.add_node("generate_sql", generate_sql)
    graph.add_node("validate_sql", validate_sql)
    graph.add_node("repair_sql", repair_sql)
    graph.add_node("execute_sql", execute_sql)
    graph.add_node("format_answer", format_answer)
    graph.add_node("validation_failed", validation_failed)

    graph.add_edge(START, "understand_question")
    graph.add_edge("understand_question", "retrieve_schema")
    graph.add_edge("retrieve_schema", "generate_sql")
    graph.add_edge("generate_sql", "validate_sql")
    graph.add_conditional_edges(
        "validate_sql",
        route_after_validation,
        {
            "execute_sql": "execute_sql",
            "repair_sql": "repair_sql",
            "validation_failed": "validation_failed",
        },
    )
    graph.add_edge("repair_sql", "validate_sql")
    graph.add_edge("execute_sql", "format_answer")
    graph.add_edge("format_answer", END)
    graph.add_edge("validation_failed", END)
    return graph.compile(checkpointer=checkpointer)


async def run_text2sql(
    graph,
    question: str,
    *,
    context_run=None,
    config: dict | None = None,
    callbacks: list | None = None,
) -> dict:
    """Execute the graph and close the Context Run with success/failure status."""
    run_config = dict(config or {})
    if callbacks:
        existing = run_config.get("callbacks")
        if existing is None:
            run_config["callbacks"] = list(callbacks)
        elif isinstance(existing, list):
            run_config["callbacks"] = [*existing, *callbacks]
        else:
            raise TypeError("config['callbacks'] must be a list when callbacks are supplied")

    if context_run is not None:
        from .langchain import ContextCallbackHandler
        existing = run_config.get("callbacks")
        if existing is None:
            existing = []
        elif not isinstance(existing, list):
            raise TypeError("config['callbacks'] must be a list for ContextCallbackHandler")
        # Graph-level nodes and LangChain spans are distinct records. Avoid
        # registering the same Context callback twice when callers supplied it.
        if not any(isinstance(item, ContextCallbackHandler) for item in existing):
            run_config["callbacks"] = [*existing, ContextCallbackHandler(context_run)]

    initial_state: Text2SQLState = {
        "question": question,
        "repair_attempts": 0,
        "context_last_node_id": None,
    }
    try:
        result = await graph.ainvoke(initial_state, config=run_config or None)
        if context_run is not None:
            await context_run.complete(output={
                "answer": result.get("answer"),
                "sql": result.get("sql"),
                "row_count": len(result.get("rows") or []),
            })
        return result
    except BaseException as exc:
        if context_run is not None:
            # Do not turn task cancellation into a normal failure status.
            try:
                if isinstance(exc, (KeyboardInterrupt, SystemExit, asyncio.CancelledError)):
                    await context_run.interrupt()
                else:
                    await context_run.fail(error=f"{type(exc).__name__}: {exc}")
            except Exception:
                # Do not replace the graph's original exception with a secondary
                # terminal-state or persistence error.
                logger.exception("Could not persist Text2SQL Run failure status")
        raise


__all__ = [
    "Text2SQLState", "SQLValidationError", "validate_read_query",
    "build_text2sql_graph", "run_text2sql",
]
