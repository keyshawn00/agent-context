import asyncio
from agent_context import ContextEngine

async def main():
    engine = ContextEngine("sqlite+aiosqlite:///./demo_context.db")
    await engine.initialize()

    session = await engine.get_or_create_session(
        user_id="demo-user", session_id="demo-conversation", agent_id="text2sql"
    )
    run = await session.start_run(input_text="Find the top 10 customers by revenue")

    question = await run.tracker.add_node(
        node_type="Question",
        name="Original user question",
        payload={"text": "Find the top 10 customers by revenue"},
    )
    schema = await run.tracker.add_node(
        node_type="SchemaContext",
        name="Retrieved schema",
        payload={"tables": ["customers", "orders"]},
        predecessors=[question["id"]],
    )
    sql = await run.tracker.add_node(
        node_type="SQLDraft",
        name="Generated SQL",
        payload={"sql": "SELECT customer_id, SUM(amount) FROM orders GROUP BY customer_id ORDER BY 2 DESC LIMIT 10"},
        predecessors=[schema["id"]],
    )
    await run.tracker.update_node(sql["id"], status=__import__("agent_context").NodeStatus.COMPLETED)
    await run.complete(output={"message": "Query completed (demo only)"})

    print(await run.navigator.get_trajectory())
    await engine.close()

if __name__ == "__main__":
    asyncio.run(main())
