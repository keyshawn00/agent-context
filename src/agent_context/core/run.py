from sqlalchemy import update
from agent_context.persistence.models import RunORM, EventORM, NodeORM
from .utils import new_id, utc_now
from .enums import RunStatus
from .tracker import Tracker
from .navigator import Navigator
from .checkpoint import CheckpointManager


_TERMINAL_STATUSES = (
    RunStatus.COMPLETED.value, RunStatus.FAILED.value,
    RunStatus.CANCELLED.value, RunStatus.INTERRUPTED.value,
)


class AgentRun:
    def __init__(self, database, run_id: str):
        self.database = database
        self.id = run_id
        self.tracker = Tracker(database, run_id)
        self.navigator = Navigator(database, run_id)
        self.checkpoint = CheckpointManager(database, run_id, self.navigator)

    async def heartbeat(self) -> str:
        """Refresh the liveness timestamp for a currently running Run.

        Applications with long-running workflows should call this periodically,
        more frequently than the stale timeout configured for recovery.
        """
        now = utc_now()
        async with self.database.session_factory() as db:
            result = await db.execute(
                update(RunORM)
                .where(RunORM.id == self.id, RunORM.status == RunStatus.RUNNING.value)
                .values(heartbeat_at=now)
            )
            if result.rowcount != 1:
                existing = await db.get(RunORM, self.id)
                if existing is None:
                    raise ValueError(f"Run not found: {self.id}")
                raise ValueError(f"Cannot heartbeat run in status {existing.status}")
            await db.commit()
        return now.isoformat()

    async def complete(self, *, output: dict | None = None) -> None:
        await self._finish(RunStatus.COMPLETED, output)

    async def fail(self, *, error: str, output: dict | None = None) -> None:
        result = dict(output or {})
        result["error"] = error
        await self._finish(RunStatus.FAILED, result)

    async def cancel(self) -> None:
        await self._finish(RunStatus.CANCELLED, None)

    async def interrupt(self) -> None:
        await self._finish(RunStatus.INTERRUPTED, None)

    async def _finish(self, status: RunStatus, output: dict | None) -> None:
        now = utc_now()
        async with self.database.session_factory() as db:
            async with db.begin():
                # A conditional UPDATE makes the terminal transition and event
                # sequence allocation atomic. Concurrent finish/write calls cannot
                # both observe a writable state and append the same sequence.
                result = await db.execute(
                    update(RunORM)
                    .where(
                        RunORM.id == self.id,
                        RunORM.status.not_in(_TERMINAL_STATUSES),
                    )
                    .values(
                        status=status.value,
                        output_json=output,
                        finished_at=now,
                        last_event_seq=RunORM.last_event_seq + 1,
                    )
                    .returning(RunORM.last_event_seq)
                )
                sequence = result.scalar_one_or_none()
                if sequence is None:
                    existing = await db.get(RunORM, self.id)
                    if existing is None:
                        raise ValueError(f"Run not found: {self.id}")
                    raise ValueError(f"Run is already terminal: {existing.status}")

                # A terminal Run cannot be recovered again. Ensure no child node
                # remains visibly RUNNING after the Run has closed.
                await db.execute(
                    update(NodeORM)
                    .where(NodeORM.run_id == self.id, NodeORM.status == "RUNNING")
                    .values(status="INTERRUPTED", updated_at=now)
                )
                db.add(EventORM(
                    id=new_id(), run_id=self.id, node_id=None,
                    sequence=sequence, event_type=f"RUN_{status.value}",
                    payload_json=output or {}, created_at=now
                ))
