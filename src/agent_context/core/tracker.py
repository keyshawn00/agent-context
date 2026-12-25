from contextlib import asynccontextmanager
import hashlib
import json

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from agent_context.persistence.models import RunORM, NodeORM, EdgeORM, EventORM
from .utils import new_id, utc_now
from .enums import NodeStatus, EdgeType
from .errors import DuplicateEdgeError, DuplicatePredecessorError
from .validation import require_string, optional_string, require_mapping


class NodeHandle:
    """Convenience handle for a node whose lifecycle is managed by a context block."""

    def __init__(self, tracker: "Tracker", node: dict):
        self._tracker = tracker
        self.id = node["id"]
        self.node_type = node["node_type"]
        self.name = node.get("name")
        self._closed = False

    def _ensure_open(self) -> None:
        if self._closed:
            raise ValueError(f"Node handle is already closed: {self.id}")

    async def set_input(self, value) -> dict:
        self._ensure_open()
        return await self._tracker.patch_node_payload(self.id, {"input": value})

    async def set_output(self, value) -> dict:
        self._ensure_open()
        return await self._tracker.patch_node_payload(self.id, {"output": value})

    async def update_payload(self, patch: dict) -> dict:
        self._ensure_open()
        return await self._tracker.patch_node_payload(self.id, patch)

    async def complete(self) -> dict:
        if self._closed:
            raise ValueError(f"Node handle is already closed: {self.id}")
        result = await self._tracker.update_node(self.id, status=NodeStatus.COMPLETED)
        self._closed = True
        return result

    async def fail(self, error: str) -> dict:
        if self._closed:
            raise ValueError(f"Node handle is already closed: {self.id}")
        result = await self._tracker.patch_node_payload(
            self.id, {"error": error}, status=NodeStatus.FAILED
        )
        self._closed = True
        return result


class Tracker:
    def __init__(self, database, run_id: str):
        self.database = database
        self.run_id = run_id

    async def _next_sequence(self, db) -> int:
        result = await db.execute(
            update(RunORM)
            .where(RunORM.id == self.run_id, RunORM.status == "RUNNING")
            .values(last_event_seq=RunORM.last_event_seq + 1, heartbeat_at=utc_now())
            .returning(RunORM.last_event_seq)
        )
        seq = result.scalar_one_or_none()
        if seq is None:
            run = await db.get(RunORM, self.run_id)
            if run is None:
                raise ValueError(f"Run not found: {self.run_id}")
            raise ValueError(f"Cannot write to run in status {run.status}")
        return seq

    async def _assert_acyclic(self, db, source_id: str, target_id: str) -> None:
        result = await db.execute(select(EdgeORM.source_node_id, EdgeORM.target_node_id).where(
            EdgeORM.run_id == self.run_id, EdgeORM.edge_type == EdgeType.DEPENDS_ON.value
        ))
        adjacency = {}
        for src, dst in result.all():
            adjacency.setdefault(src, []).append(dst)
        stack, visited = [target_id], set()
        while stack:
            current = stack.pop()
            if current == source_id:
                raise ValueError("depends_on edge would create a cycle")
            if current not in visited:
                visited.add(current)
                stack.extend(adjacency.get(current, []))

    async def add_node(
        self, *, node_type: str, payload: dict | None = None,
        name: str | None = None, status: NodeStatus = NodeStatus.COMPLETED,
        predecessors: list[str] | None = None, edge_type: EdgeType = EdgeType.DEPENDS_ON
    ) -> dict:
        node_type = require_string(node_type, "node_type", max_length=100)
        name = optional_string(name, "name", max_length=255)
        payload = require_mapping(payload, "payload", allow_none=True)
        if not isinstance(status, NodeStatus):
            raise TypeError("status must be a NodeStatus")
        if not isinstance(edge_type, EdgeType):
            raise TypeError("edge_type must be an EdgeType")
        if predecessors is None:
            predecessors = []
        if not isinstance(predecessors, (list, tuple)):
            raise TypeError("predecessors must be a list or tuple of node IDs")
        predecessors = [require_string(value, "predecessor_id", max_length=36) for value in predecessors]
        if len(set(predecessors)) != len(predecessors):
            duplicate = next(value for index, value in enumerate(predecessors) if value in predecessors[:index])
            raise DuplicatePredecessorError(duplicate)
        node_id, now = new_id(), utc_now()
        async with self.database.session_factory() as db:
            async with db.begin():
                seq = await self._next_sequence(db)
                run = await db.get(RunORM, self.run_id)
                for predecessor_id in predecessors:
                    predecessor = await db.get(NodeORM, predecessor_id)
                    if predecessor is None or predecessor.run_id != self.run_id:
                        raise ValueError(f"Predecessor does not belong to this run: {predecessor_id}")
                    if edge_type == EdgeType.DEPENDS_ON:
                        await self._assert_acyclic(db, predecessor_id, node_id)
                node = NodeORM(
                    id=node_id, run_id=self.run_id, node_type=node_type, name=name,
                    status=status.value, payload_json=payload or {}, version=1,
                    created_at=now, updated_at=now
                )
                db.add(node)
                await db.flush()
                for predecessor_id in predecessors:
                    db.add(EdgeORM(
                        id=new_id(), run_id=self.run_id, source_node_id=predecessor_id,
                        target_node_id=node_id, edge_type=edge_type.value,
                        metadata_json={}, created_at=now
                    ))
                frontier = list(run.frontier_json or [])
                frontier = [item for item in frontier if item not in predecessors]
                if not predecessors and not frontier:
                    run.initial_node_id = node_id
                frontier.append(node_id)
                run.frontier_json = frontier
                db.add(EventORM(
                    id=new_id(), run_id=self.run_id, node_id=node_id, sequence=seq,
                    event_type="NODE_CREATED",
                    payload_json={"node_type": node_type, "status": status.value},
                    created_at=now
                ))
            return {
                "id": node_id, "run_id": self.run_id, "node_type": node_type,
                "name": name, "status": status.value, "payload": payload or {},
                "version": 1, "created_at": now.isoformat()
            }

    @asynccontextmanager
    async def node(
        self, node_type: str, *, name: str | None = None,
        input=None, payload: dict | None = None,
        predecessors: list[str] | None = None,
        edge_type: EdgeType = EdgeType.DEPENDS_ON,
    ):
        """Create a RUNNING node; complete it on success and fail it on exception."""
        initial_payload = dict(payload or {})
        if input is not None:
            initial_payload["input"] = input
        node = await self.add_node(
            node_type=node_type, name=name, payload=initial_payload,
            status=NodeStatus.RUNNING, predecessors=predecessors, edge_type=edge_type,
        )
        handle = NodeHandle(self, node)
        try:
            yield handle
        except BaseException as exc:
            if not handle._closed:
                try:
                    await handle.fail(f"{type(exc).__name__}: {exc}")
                except Exception:
                    # Preserve the original application exception/cancellation.
                    pass
            raise
        else:
            if not handle._closed:
                await handle.complete()

    async def update_node(
        self, node_id: str, *, payload: dict | None = None,
        status: NodeStatus | None = None
    ) -> dict:
        """Update a node. `payload` replaces the existing payload for compatibility."""
        node_id = require_string(node_id, "node_id", max_length=36)
        if payload is not None:
            payload = require_mapping(payload, "payload")
        if status is not None and not isinstance(status, NodeStatus):
            raise TypeError("status must be a NodeStatus")
        now = utc_now()
        async with self.database.session_factory() as db:
            async with db.begin():
                seq = await self._next_sequence(db)
                node = await db.get(NodeORM, node_id)
                if node is None or node.run_id != self.run_id:
                    raise ValueError(f"Node not found in this run: {node_id}")
                if payload is not None:
                    node.payload_json = payload
                if status is not None:
                    node.status = status.value
                node.version += 1
                node.updated_at = now
                db.add(EventORM(
                    id=new_id(), run_id=self.run_id, node_id=node_id, sequence=seq,
                    event_type="NODE_UPDATED",
                    payload_json={"version": node.version, "status": node.status},
                    created_at=now
                ))
            return {"id": node.id, "status": node.status, "payload": node.payload_json, "version": node.version}

    async def patch_node_payload(
        self, node_id: str, patch: dict, *, status: NodeStatus | None = None
    ) -> dict:
        """Atomically shallow-merge payload keys, preserving unrelated fields."""
        node_id = require_string(node_id, "node_id", max_length=36)
        patch = require_mapping(patch, "patch")
        if status is not None and not isinstance(status, NodeStatus):
            raise TypeError("status must be a NodeStatus")
        now = utc_now()
        async with self.database.session_factory() as db:
            async with db.begin():
                seq = await self._next_sequence(db)
                node = await db.get(NodeORM, node_id)
                if node is None or node.run_id != self.run_id:
                    raise ValueError(f"Node not found in this run: {node_id}")
                merged = dict(node.payload_json or {})
                merged.update(patch)
                node.payload_json = merged
                if status is not None:
                    node.status = status.value
                node.version += 1
                node.updated_at = now
                db.add(EventORM(
                    id=new_id(), run_id=self.run_id, node_id=node_id, sequence=seq,
                    event_type="NODE_UPDATED",
                    payload_json={"version": node.version, "status": node.status,
                                  "patched_keys": list(patch)},
                    created_at=now
                ))
            return {"id": node.id, "status": node.status, "payload": node.payload_json, "version": node.version}

    async def record_event(
        self, event_type: str, *, payload: dict | None = None,
        node_id: str | None = None, idempotency_key: str | None = None,
    ) -> dict:
        """Append a custom event, optionally deduplicated within this Run.

        Reusing a key with identical event content returns the original event.
        Reusing it with different content raises ValueError. This protects the
        Context event log; it does not make external business operations exactly-once.
        """
        event_type = require_string(event_type, "event_type", max_length=100)
        payload = require_mapping(payload, "payload", allow_none=True)
        if node_id is not None:
            node_id = require_string(node_id, "node_id", max_length=36)
        if idempotency_key is not None:
            idempotency_key = require_string(idempotency_key, "idempotency_key", max_length=255)
        event_payload = payload or {}
        canonical = json.dumps(
            {"event_type": event_type, "node_id": node_id, "payload": event_payload},
            sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        )
        payload_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        now, event_id = utc_now(), new_id()
        async with self.database.session_factory() as db:
            async with db.begin():
                # Acquire the Run's write lock/sequence first, then check the key.
                # This both verifies RUNNING status and serializes concurrent attempts.
                seq = await self._next_sequence(db)
                if idempotency_key is not None:
                    existing_result = await db.execute(select(EventORM).where(
                        EventORM.run_id == self.run_id,
                        EventORM.idempotency_key == idempotency_key,
                    ))
                    existing = existing_result.scalar_one_or_none()
                    if existing is not None:
                        # We acquired the Run write lock via _next_sequence. Undo the
                        # provisional allocation before returning the pre-existing event.
                        await db.execute(
                            update(RunORM)
                            .where(RunORM.id == self.run_id)
                            .values(last_event_seq=RunORM.last_event_seq - 1)
                        )
                        if existing.payload_hash != payload_hash:
                            raise ValueError("idempotency_key already used with different event content")
                        return self._event_result(existing)
                if node_id is not None:
                    node = await db.get(NodeORM, node_id)
                    if node is None or node.run_id != self.run_id:
                        raise ValueError(f"Node not found in this run: {node_id}")
                event = EventORM(
                    id=event_id, run_id=self.run_id, node_id=node_id,
                    sequence=seq, event_type=event_type,
                    idempotency_key=idempotency_key, payload_hash=payload_hash,
                    payload_json=event_payload, created_at=now,
                )
                db.add(event)
        return {"id": event_id, "run_id": self.run_id, "sequence": seq,
                "node_id": node_id, "event_type": event_type, "payload": event_payload,
                "idempotency_key": idempotency_key, "payload_hash": payload_hash}

    @staticmethod
    def _operation_idempotency_key(operation_key: str, phase: str) -> str:
        digest = hashlib.sha256(operation_key.encode("utf-8")).hexdigest()
        return f"operation:{digest}:{phase}"

    async def start_operation(
        self,
        operation_key: str,
        operation_type: str,
        *,
        payload: dict | None = None,
        node_id: str | None = None,
    ) -> dict:
        """Durably record intent before invoking an external side effect.

        Call this *before* executing SQL, sending a message, charging a payment,
        or invoking another non-transactional system. If the process dies before a
        terminal operation event is written, recovery will expose the operation as
        requiring reconciliation rather than silently retrying it.
        """
        operation_key = require_string(operation_key, "operation_key", max_length=255)
        operation_type = require_string(operation_type, "operation_type", max_length=100)
        payload = require_mapping(payload, "payload", allow_none=True)
        if node_id is not None:
            node_id = require_string(node_id, "node_id", max_length=36)
        return await self.record_event(
            "OPERATION_STARTED",
            payload={
                "operation_key": operation_key,
                "operation_type": operation_type,
                "input": payload or {},
            },
            node_id=node_id,
            idempotency_key=self._operation_idempotency_key(operation_key, "started"),
        )

    async def complete_operation(
        self,
        operation_key: str,
        *,
        result: dict | None = None,
        node_id: str | None = None,
    ) -> dict:
        """Record successful completion of a previously started operation."""
        operation_key = require_string(operation_key, "operation_key", max_length=255)
        result = require_mapping(result, "result", allow_none=True)
        if node_id is not None:
            node_id = require_string(node_id, "node_id", max_length=36)
        return await self._finish_operation(
            operation_key, "OPERATION_SUCCEEDED", {"result": result}, node_id
        )

    async def fail_operation(
        self,
        operation_key: str,
        *,
        error: str,
        node_id: str | None = None,
    ) -> dict:
        """Record a known failure of a previously started operation."""
        error = require_string(error, "error", max_length=4000)
        operation_key = require_string(operation_key, "operation_key", max_length=255)
        if node_id is not None:
            node_id = require_string(node_id, "node_id", max_length=36)
        return await self._finish_operation(
            operation_key, "OPERATION_FAILED", {"error": error}, node_id
        )

    async def _finish_operation(
        self, operation_key: str, event_type: str, outcome: dict,
        node_id: str | None,
    ) -> dict:
        operation_key = require_string(operation_key, "operation_key", max_length=255)
        if node_id is not None:
            node_id = require_string(node_id, "node_id", max_length=36)
        async with self.database.session_factory() as db:
            result = await db.execute(select(EventORM).where(
                EventORM.run_id == self.run_id,
                EventORM.event_type == "OPERATION_STARTED",
            ).order_by(EventORM.sequence))
            exists = any(
                (event.payload_json or {}).get("operation_key") == operation_key
                for event in result.scalars().all()
            )
        if not exists:
            raise ValueError(f"Operation has not been started: {operation_key}")
        return await self.record_event(
            event_type,
            payload={"operation_key": operation_key, **outcome},
            node_id=node_id,
            idempotency_key=self._operation_idempotency_key(operation_key, "terminal"),
        )

    @staticmethod
    def _event_result(event: EventORM) -> dict:
        return {"id": event.id, "run_id": event.run_id, "sequence": event.sequence,
                "node_id": event.node_id, "event_type": event.event_type,
                "payload": event.payload_json, "idempotency_key": event.idempotency_key,
                "payload_hash": event.payload_hash}

    async def add_edge(
        self, *, source_node_id: str, target_node_id: str,
        edge_type: EdgeType = EdgeType.DEPENDS_ON, metadata: dict | None = None
    ) -> dict:
        source_node_id = require_string(source_node_id, "source_node_id", max_length=36)
        target_node_id = require_string(target_node_id, "target_node_id", max_length=36)
        if not isinstance(edge_type, EdgeType):
            raise TypeError("edge_type must be an EdgeType")
        metadata = require_mapping(metadata, "metadata", allow_none=True)
        now, edge_id = utc_now(), new_id()
        try:
            async with self.database.session_factory() as db:
                async with db.begin():
                    seq = await self._next_sequence(db)
                    existing_result = await db.execute(select(EdgeORM.id).where(
                        EdgeORM.run_id == self.run_id,
                        EdgeORM.source_node_id == source_node_id,
                        EdgeORM.target_node_id == target_node_id,
                        EdgeORM.edge_type == edge_type.value,
                    ))
                    if existing_result.scalar_one_or_none() is not None:
                        raise DuplicateEdgeError(source_node_id, target_node_id, edge_type.value)
                    source = await db.get(NodeORM, source_node_id)
                    target = await db.get(NodeORM, target_node_id)
                    if source is None or source.run_id != self.run_id:
                        raise ValueError(f"Source node does not belong to this run: {source_node_id}")
                    if target is None or target.run_id != self.run_id:
                        raise ValueError(f"Target node does not belong to this run: {target_node_id}")
                    if edge_type == EdgeType.DEPENDS_ON:
                        await self._assert_acyclic(db, source_node_id, target_node_id)
                    db.add(EdgeORM(
                        id=edge_id, run_id=self.run_id, source_node_id=source_node_id,
                        target_node_id=target_node_id, edge_type=edge_type.value,
                        metadata_json=metadata or {}, created_at=now
                    ))
                    db.add(EventORM(
                        id=new_id(), run_id=self.run_id, node_id=target_node_id,
                        sequence=seq, event_type="EDGE_CREATED",
                        payload_json={"source_node_id": source_node_id,
                                      "target_node_id": target_node_id,
                                      "edge_type": edge_type.value},
                        created_at=now
                    ))
        except IntegrityError as exc:
            # A concurrent insert may win after the preflight duplicate check.
            async with self.database.session_factory() as check_db:
                duplicate_result = await check_db.execute(select(EdgeORM.id).where(
                    EdgeORM.run_id == self.run_id,
                    EdgeORM.source_node_id == source_node_id,
                    EdgeORM.target_node_id == target_node_id,
                    EdgeORM.edge_type == edge_type.value,
                ))
                if duplicate_result.scalar_one_or_none() is not None:
                    raise DuplicateEdgeError(source_node_id, target_node_id, edge_type.value) from exc
            raise
        return {"id": edge_id, "source_node_id": source_node_id,
                "target_node_id": target_node_id, "edge_type": edge_type.value}
