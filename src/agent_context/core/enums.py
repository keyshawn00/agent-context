from enum import StrEnum

class RunStatus(StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    INTERRUPTED = "INTERRUPTED"

class NodeStatus(StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    INTERRUPTED = "INTERRUPTED"
    SKIPPED = "SKIPPED"

class EdgeType(StrEnum):
    DEPENDS_ON = "depends_on"
    PRODUCED = "produced"
    REFERENCES = "references"
    RETRIES = "retries"
    RELATED_TO = "related_to"
