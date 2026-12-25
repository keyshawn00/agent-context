from agent_context.persistence.models import SessionORM, RunORM
from .utils import new_id, utc_now
from .run import AgentRun
from .validation import require_string, require_mapping

class AgentSession:
    def __init__(self, database, session_id: str):
        self.database = database
        self.id = session_id

    async def start_run(self, *, input_text: str | None = None, metadata: dict | None = None) -> AgentRun:
        if input_text is not None and not isinstance(input_text, str):
            raise TypeError("input_text must be a string or None")
        metadata = require_mapping(metadata, "metadata", allow_none=True)
        run_id = new_id()
        now = utc_now()
        async with self.database.session_factory() as db:
            session = await db.get(SessionORM, self.id)
            if session is None:
                raise ValueError(f"Session not found: {self.id}")
            session.updated_at = now
            db.add(RunORM(
                id=run_id, session_id=self.id, status="RUNNING",
                input_text=input_text, frontier_json=[], last_event_seq=0,
                started_at=now, heartbeat_at=now, metadata_json=metadata or {}, created_at=now
            ))
            await db.commit()
        return AgentRun(self.database, run_id)

    async def get_run(self, run_id: str) -> AgentRun:
        """Reopen a run belonging to this session after process/engine restart."""
        run_id = require_string(run_id, "run_id", max_length=36)
        async with self.database.session_factory() as db:
            run = await db.get(RunORM, run_id)
            if run is None or run.session_id != self.id:
                raise ValueError(f"Run not found in this session: {run_id}")
        return AgentRun(self.database, run_id)
