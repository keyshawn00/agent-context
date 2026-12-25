"""Human-readable summaries for persisted Agent Context trajectories.

This module is deliberately dependency-free. It formats data returned by
``Navigator.get_trajectory()`` and does not perform database I/O.
"""
from __future__ import annotations

from typing import Any, Mapping


def build_execution_report(
    trajectory: Mapping[str, Any],
    result: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a compact, JSON-serializable report from a trajectory and result.

    The original trajectory is not modified. Repeated node types are retained
    in ``execution_flow`` because they may represent retries or repair loops.
    """
    result = result or {}
    nodes = list(trajectory.get("nodes") or [])
    edges = list(trajectory.get("edges") or [])
    events = list(trajectory.get("events") or [])

    terminal_event = next(
        (event for event in reversed(events)
         if str(event.get("event_type", "")).startswith("RUN_")),
        None,
    )
    terminal_type = terminal_event.get("event_type") if terminal_event else None
    status = {
        "RUN_COMPLETED": "COMPLETED",
        "RUN_FAILED": "FAILED",
        "RUN_INTERRUPTED": "INTERRUPTED",
        "RUN_CANCELLED": "CANCELLED",
    }.get(terminal_type, "IN_PROGRESS")

    repair_count = sum(
        1 for node in nodes
        if str(node.get("node_type", "")).lower() in {"sqlrepair", "repair"}
    )
    rows = result.get("rows")
    if rows is None and terminal_event:
        rows = terminal_event.get("payload", {}).get("row_count")
    row_count = len(rows) if isinstance(rows, (list, tuple)) else rows

    sql = result.get("sql")
    if sql is None:
        for node in reversed(nodes):
            payload = node.get("payload") or {}
            if isinstance(payload, Mapping) and payload.get("sql"):
                sql = payload["sql"]
                break

    answer = result.get("answer")
    if answer is None and terminal_event:
        answer = (terminal_event.get("payload") or {}).get("answer")

    return {
        "run_id": trajectory.get("run_id"),
        "status": status,
        "node_count": len(nodes),
        "edge_count": len(edges),
        "event_count": len(events),
        "repair_count": repair_count,
        "row_count": row_count,
        "answer": answer,
        "sql": sql,
        "execution_flow": [
            {
                "node_type": node.get("node_type", "Unknown"),
                "name": node.get("name"),
                "status": node.get("status", "UNKNOWN"),
            }
            for node in nodes
        ],
    }


def format_execution_report(report: Mapping[str, Any]) -> str:
    """Render a report from :func:`build_execution_report` as terminal text."""
    lines = [
        "Agent Execution Report",
        "=" * 72,
        f"Run ID:       {report.get('run_id') or '-'}",
        f"Status:       {report.get('status', 'UNKNOWN')}",
        f"Nodes:        {report.get('node_count', 0)}",
        f"Edges:        {report.get('edge_count', 0)}",
        f"Events:       {report.get('event_count', 0)}",
        f"SQL repairs:  {report.get('repair_count', 0)}",
        f"Rows:         {report.get('row_count') if report.get('row_count') is not None else '-'}",
        "",
        "Execution Flow",
        "-" * 72,
    ]
    flow = report.get("execution_flow") or []
    if not flow:
        lines.append("(no nodes recorded)")
    for index, node in enumerate(flow, start=1):
        node_type = node.get("node_type", "Unknown")
        name = node.get("name")
        label = f"{node_type} ({name})" if name and name != node_type else node_type
        lines.append(f"{index:>2}. {label:<38} [{node.get('status', 'UNKNOWN')}]")

    if report.get("answer") is not None:
        lines.extend(["", "Answer", "-" * 72, str(report["answer"])])
    if report.get("sql"):
        lines.extend(["", "Final SQL", "-" * 72, str(report["sql"])])
    return "\n".join(lines)
