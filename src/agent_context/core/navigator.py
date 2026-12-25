import inspect
from sqlalchemy import select

from agent_context.persistence.models import NodeORM, EdgeORM, EventORM, RunORM


def _node_dict(n):
    return {"id": n.id, "run_id": n.run_id, "node_type": n.node_type,
            "name": n.name, "status": n.status, "payload": n.payload_json,
            "version": n.version, "created_at": n.created_at.isoformat(),
            "updated_at": n.updated_at.isoformat()}


def _event_dict(e):
    return {"id": e.id, "run_id": e.run_id, "sequence": e.sequence,
            "node_id": e.node_id, "event_type": e.event_type,
            "idempotency_key": e.idempotency_key, "payload_hash": e.payload_hash,
            "payload": e.payload_json, "created_at": e.created_at.isoformat()}


class Navigator:
    def __init__(self, database, run_id: str):
        self.database = database
        self.run_id = run_id

    async def get_node(self, node_id: str) -> dict | None:
        async with self.database.session_factory() as db:
            node = await db.get(NodeORM, node_id)
            if node is None or node.run_id != self.run_id:
                return None
            return _node_dict(node)

    async def list_nodes(
        self, *, status: str | None = None, node_type: str | None = None,
        limit: int | None = None, offset: int = 0,
    ) -> list[dict]:
        if offset < 0 or (limit is not None and limit < 1):
            raise ValueError("offset must be >= 0 and limit must be >= 1")
        stmt = select(NodeORM).where(NodeORM.run_id == self.run_id)
        if status is not None:
            stmt = stmt.where(NodeORM.status == getattr(status, "value", status))
        if node_type is not None:
            stmt = stmt.where(NodeORM.node_type == node_type)
        stmt = stmt.order_by(NodeORM.created_at, NodeORM.id).offset(offset)
        if limit is not None:
            stmt = stmt.limit(limit)
        async with self.database.session_factory() as db:
            result = await db.execute(stmt)
            return [_node_dict(n) for n in result.scalars().all()]

    async def list_events(
        self, *, event_type: str | None = None, node_id: str | None = None,
        after_sequence: int | None = None, limit: int | None = None,
    ) -> list[dict]:
        if limit is not None and limit < 1:
            raise ValueError("limit must be >= 1")
        stmt = select(EventORM).where(EventORM.run_id == self.run_id)
        if event_type is not None:
            stmt = stmt.where(EventORM.event_type == event_type)
        if node_id is not None:
            stmt = stmt.where(EventORM.node_id == node_id)
        if after_sequence is not None:
            stmt = stmt.where(EventORM.sequence > after_sequence)
        stmt = stmt.order_by(EventORM.sequence)
        if limit is not None:
            stmt = stmt.limit(limit)
        async with self.database.session_factory() as db:
            result = await db.execute(stmt)
            return [_event_dict(e) for e in result.scalars().all()]


    async def list_operations(self) -> list[dict]:
        """Return the durable side-effect journal reconstructed from events.

        An operation with a start event but no terminal event is never assumed to
        have failed or succeeded. Its status is IN_PROGRESS while the Run is active,
        and RECONCILIATION_REQUIRED once the Run is no longer active.
        """
        async with self.database.session_factory() as db:
            run = await db.get(RunORM, self.run_id)
            if run is None:
                raise ValueError(f"Run not found: {self.run_id}")
            result = await db.execute(
                select(EventORM).where(EventORM.run_id == self.run_id)
                .order_by(EventORM.sequence)
            )
            events = list(result.scalars().all())

        operations: dict[str, dict] = {}
        for event in events:
            payload = event.payload_json or {}
            if event.event_type == "OPERATION_STARTED":
                key = payload.get("operation_key")
                if not isinstance(key, str) or not key:
                    continue
                operations[key] = {
                    "operation_key": key,
                    "operation_type": payload.get("operation_type"),
                    "input": payload.get("input", {}),
                    "started_sequence": event.sequence,
                    "terminal_sequence": None,
                    "result": None,
                    "error": None,
                    "status": "IN_PROGRESS",
                }
            elif event.event_type in ("OPERATION_SUCCEEDED", "OPERATION_FAILED"):
                key = payload.get("operation_key")
                operation = operations.get(key)
                if operation is None:
                    # Ignore orphan terminal records rather than fabricating an intent.
                    continue
                operation["terminal_sequence"] = event.sequence
                if event.event_type == "OPERATION_SUCCEEDED":
                    operation["status"] = "SUCCEEDED"
                    operation["result"] = payload.get("result", {})
                else:
                    operation["status"] = "FAILED"
                    operation["error"] = payload.get("error")

        if run.status != "RUNNING":
            for operation in operations.values():
                if operation["status"] == "IN_PROGRESS":
                    operation["status"] = "RECONCILIATION_REQUIRED"
        return list(operations.values())

    async def list_unresolved_operations(self) -> list[dict]:
        """List side effects that are active or whose outcome is uncertain.

        This method is read-only. It does not retry, compensate, or query the
        external system; the application must reconcile using its own business key.
        """
        operations = await self.list_operations()
        return [
            operation for operation in operations
            if operation["status"] in ("IN_PROGRESS", "RECONCILIATION_REQUIRED")
        ]


    async def replay_events(
        self, initial_state, reducer, *, after_sequence: int = 0,
        through_sequence: int | None = None, require_contiguous: bool = True,
    ) -> dict:
        """Fold persisted events into an application-owned state snapshot.

        ``reducer(state, event)`` must be a synchronous, deterministic, side-effect-free
        function. Replay never invokes graph nodes, tools, SQL, or external services.
        The sequence range is validated before any reducer call.
        """
        if not isinstance(after_sequence, int) or after_sequence < 0:
            raise ValueError("after_sequence must be a non-negative integer")
        if through_sequence is not None and (
            not isinstance(through_sequence, int) or through_sequence < after_sequence
        ):
            raise ValueError("through_sequence must be >= after_sequence")
        if not callable(reducer):
            raise TypeError("reducer must be callable")

        async with self.database.session_factory() as db:
            run = await db.get(RunORM, self.run_id)
            if run is None:
                raise ValueError(f"Run not found: {self.run_id}")
            latest_sequence = run.last_event_seq
        end_sequence = latest_sequence if through_sequence is None else through_sequence
        if end_sequence > latest_sequence:
            raise ValueError(
                f"through_sequence {end_sequence} is ahead of run event sequence {latest_sequence}"
            )

        events = await self.list_events(after_sequence=after_sequence)
        events = [event for event in events if event["sequence"] <= end_sequence]
        expected = after_sequence + 1
        for event in events:
            if require_contiguous and event["sequence"] != expected:
                raise EventReplayError(
                    f"Event sequence gap: expected {expected}, found {event['sequence']}"
                )
            expected = event["sequence"] + 1
        if require_contiguous and expected != end_sequence + 1:
            raise EventReplayError(
                f"Event sequence gap: expected {expected}, boundary is {end_sequence}"
            )

        state = initial_state
        for event in events:
            next_state = reducer(state, event)
            if inspect.isawaitable(next_state):
                close = getattr(next_state, "close", None)
                if close is not None:
                    close()
                raise TypeError("reducer must be synchronous; awaitable result is not supported")
            state = next_state
        return {
            "run_id": self.run_id, "state": state,
            "after_sequence": after_sequence, "through_sequence": end_sequence,
            "applied_event_count": len(events),
            "last_applied_sequence": events[-1]["sequence"] if events else after_sequence,
        }


    async def get_trajectory(self) -> dict:
        async with self.database.session_factory() as db:
            nodes_result = await db.execute(
                select(NodeORM).where(NodeORM.run_id == self.run_id).order_by(NodeORM.created_at, NodeORM.id)
            )
            edges_result = await db.execute(
                select(EdgeORM).where(EdgeORM.run_id == self.run_id).order_by(EdgeORM.created_at, EdgeORM.id)
            )
            events_result = await db.execute(
                select(EventORM).where(EventORM.run_id == self.run_id).order_by(EventORM.sequence)
            )
            nodes, edges, events = nodes_result.scalars().all(), edges_result.scalars().all(), events_result.scalars().all()
            return {
                "run_id": self.run_id,
                "nodes": [{"id": n.id, "node_type": n.node_type, "name": n.name,
                           "status": n.status, "payload": n.payload_json, "version": n.version}
                          for n in nodes],
                "edges": [{"id": e.id, "source": e.source_node_id, "target": e.target_node_id,
                           "edge_type": e.edge_type} for e in edges],
                "events": [{"id": e.id, "sequence": e.sequence, "node_id": e.node_id,
                            "event_type": e.event_type, "idempotency_key": e.idempotency_key,
                            "payload_hash": e.payload_hash, "payload": e.payload_json} for e in events],
            }


class EventReplayError(ValueError):
    """Raised when the persisted event stream cannot be replayed safely."""
