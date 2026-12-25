"""Provider-neutral LangGraph + Agent Context Text2SQL demo.

Run from the project root after:
    python -m pip install -e ".[dev,integrations]"
    alembic upgrade head
    python examples/text2sql_langgraph_demo.py
"""
from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path

from agent_context import ContextEngine, build_execution_report, format_execution_report
from agent_context.integrations.text2sql_graph import build_text2sql_graph, run_text2sql


DB_PATH = Path("./demo_sales.db").resolve()


def prepare_demo_database() -> None:
    with sqlite3.connect(DB_PATH) as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS sales (
                product_name TEXT NOT NULL,
                sale_date TEXT NOT NULL,
                amount REAL NOT NULL
            )
        """)
        connection.execute("DELETE FROM sales")
        connection.executemany(
            "INSERT INTO sales(product_name, sale_date, amount) VALUES (?, ?, ?)",
            [
                ("Keyboard", "2026-12-23", 1200),
                ("Monitor", "2026-12-23", 5200),
                ("Mouse", "2026-12-23", 800),
                ("Laptop", "2026-12-23", 9800),
                ("Dock", "2026-12-23", 2100),
                ("Monitor", "2026-12-22", 3000),
            ],
        )


async def schema_provider(_question: str) -> str:
    return "sales(product_name TEXT, sale_date TEXT, amount REAL)"


async def sql_generator(_question: str, _schema: str) -> str:
    # Deliberately use a wrong column name to demonstrate the repair loop.
    return "SELECT product, SUM(amount) AS total FROM sales " \
           "WHERE sale_date = '2026-12-23' GROUP BY product ORDER BY total DESC LIMIT 5"


async def sql_repairer(_sql: str, _error: str, _schema: str) -> str:
    return "SELECT product_name, SUM(amount) AS total FROM sales " \
           "WHERE sale_date = '2026-12-23' GROUP BY product_name ORDER BY total DESC LIMIT 5"


async def sql_executor(sql: str) -> list[dict]:
    # Read-only SQLite connection: an additional safety boundary for this demo.
    uri = f"file:{DB_PATH.as_posix()}?mode=ro"

    def execute() -> list[dict]:
        with sqlite3.connect(uri, uri=True) as connection:
            connection.row_factory = sqlite3.Row
            return [dict(row) for row in connection.execute(sql).fetchall()]

    return await asyncio.to_thread(execute)


async def main() -> None:
    prepare_demo_database()
    engine = ContextEngine("sqlite+aiosqlite:///./agent_context.db")
    await engine.initialize()
    try:
        session = await engine.get_or_create_session(
            user_id="demo-user", session_id="langgraph-demo-session", agent_id="text2sql"
        )
        run = await session.start_run(
            input_text="查询 2026-12-23 销售额最高的 5 个商品"
        )
        graph = build_text2sql_graph(
            schema_provider=schema_provider,
            sql_generator=sql_generator,
            sql_repairer=sql_repairer,
            sql_executor=sql_executor,
            context_run=run,
            max_repairs=2,
        )
        result = await run_text2sql(
            graph,
            "查询 2026-12-23 销售额最高的 5 个商品",
            context_run=run,
        )
        trajectory = await run.navigator.get_trajectory()
        report = build_execution_report(trajectory, result)
        print(format_execution_report(report))
        print("\nQuery Results")
        print("-" * 72)
        for row in result["rows"]:
            print(row)
        print("\nFull persisted trajectory remains available via:")
        print("await run.navigator.get_trajectory()")
    finally:
        await engine.close()


if __name__ == "__main__":
    asyncio.run(main())
