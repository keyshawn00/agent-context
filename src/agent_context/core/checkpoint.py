from sqlalchemy import select

from agent_context.persistence.models import CheckpointORM, RunORM
from .utils import new_id, utc_now


def _checkpoint_dict(checkpoint: CheckpointORM) -> dict:
    return {
        "id": checkpoint.id,
        "run_id": checkpoint.run_id,
        "event_sequence": checkpoint.event_sequence,
        "frontier": checkpoint.frontier_json,
        "graph_snapshot": checkpoint.graph_snapshot_json,
        "state_snapshot": checkpoint.state_snapshot_json,
        "created_at": checkpoint.created_at.isoformat(),
    }


class CheckpointManager:
    """Persist and retrieve immutable execution snapshots for one Run.

    Loading a checkpoint returns data only. It deliberately does not execute graph
    nodes, invoke tools, or replay business operations.
    """

    def __init__(self, database, run_id: str, navigator):
        self.database = database
        self.run_id = run_id
        self.navigator = navigator

    async def save(
        self,
        *,
        state_snapshot: dict,
        graph_snapshot: dict | None = None,
        frontier: list | None = None,
        event_sequence: int | None = None,
    ) -> dict:
        """Save a snapshot at the current event boundary (or an earlier boundary).

        ``state_snapshot`` should contain the application/graph state required by
        the caller to reconstruct its Agent. The SDK stores it as JSON but does not
        interpret or execute it.
        """
        if not isinstance(state_snapshot, dict):
            raise TypeError("state_snapshot must be a dict")
        if graph_snapshot is not None and not isinstance(graph_snapshot, dict):
            raise TypeError("graph_snapshot must be a dict")
        if frontier is not None and not isinstance(frontier, list):
            raise TypeError("frontier must be a list")

        async with self.database.session_factory() as db:
            async with db.begin():
                run_result = await db.execute(
                    select(RunORM).where(RunORM.id == self.run_id).with_for_update()
                )
                run = run_result.scalar_one_or_none()
                if run is None:
                    raise ValueError(f"Run not found: {self.run_id}")
                if run.status != "RUNNING":
                    raise ValueError(
                        f"Cannot save checkpoint for run in status {run.status}; expected RUNNING"
                    )
                boundary = run.last_event_seq if event_sequence is None else event_sequence
                if not isinstance(boundary, int) or boundary < 0:
                    raise ValueError("event_sequence must be a non-negative integer")
                if boundary > run.last_event_seq:
                    raise ValueError(
                        f"event_sequence {boundary} is ahead of run event sequence {run.last_event_seq}"
                    )
                saved_at = utc_now()
                run.heartbeat_at = saved_at
                checkpoint = CheckpointORM(
                    id=new_id(),
                    run_id=self.run_id,
                    event_sequence=boundary,
                    frontier_json=list(run.frontier_json or []) if frontier is None else frontier,
                    graph_snapshot_json=graph_snapshot or {},
                    state_snapshot_json=state_snapshot,
                    created_at=saved_at,
                )
                db.add(checkpoint)
                await db.flush()
                return _checkpoint_dict(checkpoint)

    async def get(self, checkpoint_id: str) -> dict | None:
        async with self.database.session_factory() as db:
            checkpoint = await db.get(CheckpointORM, checkpoint_id)
            if checkpoint is None or checkpoint.run_id != self.run_id:
                return None
            return _checkpoint_dict(checkpoint)

    async def latest(self) -> dict | None:
        async with self.database.session_factory() as db:
            result = await db.execute(
                select(CheckpointORM)
                .where(CheckpointORM.run_id == self.run_id)
                .order_by(CheckpointORM.event_sequence.desc(), CheckpointORM.created_at.desc(), CheckpointORM.id.desc())
                .limit(1)
            )
            checkpoint = result.scalar_one_or_none()
            return _checkpoint_dict(checkpoint) if checkpoint else None

    async def list(self, *, limit: int | None = None, offset: int = 0) -> list[dict]:
        if offset < 0 or (limit is not None and limit < 1):
            raise ValueError("offset must be >= 0 and limit must be >= 1")
        stmt = (
            select(CheckpointORM)
            .where(CheckpointORM.run_id == self.run_id)
            .order_by(CheckpointORM.event_sequence, CheckpointORM.created_at, CheckpointORM.id)
            .offset(offset)
        )
        if limit is not None:
            stmt = stmt.limit(limit)
        async with self.database.session_factory() as db:
            result = await db.execute(stmt)
            return [_checkpoint_dict(item) for item in result.scalars().all()]

    async def resume_context(self, checkpoint_id: str | None = None) -> dict:
        """Return a snapshot plus subsequent events for application-managed recovery.

        This is an inspection/reconstruction input, not automatic Agent resumption.
        The caller must decide which pending operations are safe to continue.
        """
        checkpoint = (
            await self.latest() if checkpoint_id is None else await self.get(checkpoint_id)
        )
        if checkpoint is None:
            raise ValueError("No checkpoint found for this run")
        events = await self.navigator.list_events(
            after_sequence=checkpoint["event_sequence"]
        )
        return {"checkpoint": checkpoint, "events_after_checkpoint": events}
