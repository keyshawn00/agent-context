from datetime import datetime, timezone
from sqlalchemy import (
    String, Text, Integer, BigInteger, DateTime, ForeignKey, ForeignKeyConstraint,
    UniqueConstraint, Index, JSON
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

def now_utc():
    return datetime.now(timezone.utc)

class Base(DeclarativeBase):
    pass

class SessionORM(Base):
    __tablename__ = "sessions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    agent_id: Mapped[str] = mapped_column(String(100), nullable=False, default="text2sql")
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="ACTIVE")
    metadata_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now_utc)
    __table_args__ = (Index("ix_sessions_user_updated", "user_id", "updated_at"),)

class RunORM(Base):
    __tablename__ = "runs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    session_id: Mapped[str] = mapped_column(ForeignKey("sessions.id", ondelete="CASCADE"), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="PENDING")
    input_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    output_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    frontier_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    initial_node_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    last_event_seq: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    metadata_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now_utc)
    __table_args__ = (Index("ix_runs_session_created", "session_id", "created_at"), Index("ix_runs_status", "status"), Index("ix_runs_status_heartbeat", "status", "heartbeat_at"))

class NodeORM(Base):
    __tablename__ = "nodes"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), nullable=False)
    node_type: Mapped[str] = mapped_column(String(100), nullable=False)
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="COMPLETED")
    payload_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now_utc)
    __table_args__ = (
        UniqueConstraint("run_id", "id", name="uq_nodes_run_id_id"),
        Index("ix_nodes_run", "run_id"),
        Index("ix_nodes_run_type", "run_id", "node_type"),
    )

class EdgeORM(Base):
    __tablename__ = "edges"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    source_node_id: Mapped[str] = mapped_column(String(36), nullable=False)
    target_node_id: Mapped[str] = mapped_column(String(36), nullable=False)
    edge_type: Mapped[str] = mapped_column(String(50), nullable=False)
    metadata_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now_utc)
    __table_args__ = (
        ForeignKeyConstraint(["run_id", "source_node_id"], ["nodes.run_id", "nodes.id"], ondelete="CASCADE"),
        ForeignKeyConstraint(["run_id", "target_node_id"], ["nodes.run_id", "nodes.id"], ondelete="CASCADE"),
        UniqueConstraint("run_id", "source_node_id", "target_node_id", "edge_type", name="uq_edge_unique"),
        Index("ix_edges_source", "source_node_id"),
        Index("ix_edges_target", "target_node_id"),
        Index("ix_edges_run_type", "run_id", "edge_type"),
    )

class EventORM(Base):
    __tablename__ = "events"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), nullable=False)
    node_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    event_type: Mapped[str] = mapped_column(String(100), nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(255), nullable=True)
    payload_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    payload_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now_utc)
    __table_args__ = (
        ForeignKeyConstraint(["run_id", "node_id"], ["nodes.run_id", "nodes.id"]),
        UniqueConstraint("run_id", "sequence", name="uq_events_run_sequence"),
        UniqueConstraint("run_id", "idempotency_key", name="uq_events_run_idempotency"),
        Index("ix_events_run_sequence", "run_id", "sequence"),
    )

class ArtifactORM(Base):
    __tablename__ = "artifacts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), nullable=False)
    artifact_type: Mapped[str] = mapped_column(String(100), nullable=False)
    storage_uri: Mapped[str] = mapped_column(Text, nullable=False)
    mime_type: Mapped[str | None] = mapped_column(String(255), nullable=True)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    checksum: Mapped[str | None] = mapped_column(String(128), nullable=True)
    metadata_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now_utc)
    __table_args__ = (Index("ix_artifacts_run", "run_id"),)

class CheckpointORM(Base):
    __tablename__ = "checkpoints"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), nullable=False)
    event_sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    frontier_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    graph_snapshot_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    state_snapshot_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=now_utc)
    __table_args__ = (Index("ix_checkpoints_run_sequence", "run_id", "event_sequence"),)
