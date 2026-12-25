"""LangGraph integration for recording graph-node execution in Agent Context.

Install with: pip install -e ".[integrations]"
"""
from __future__ import annotations

import inspect
import logging
from collections.abc import Awaitable, Callable, Mapping
from functools import wraps
from typing import Any, TypeVar

from agent_context.core.enums import NodeStatus

try:
    from langgraph.graph import END, START, StateGraph
except ImportError as exc:  # pragma: no cover - depends on optional extra
    raise ImportError(
        "LangGraph integration requires the optional dependencies. "
        'Install them with: pip install "agent-context[integrations]"'
    ) from exc


logger = logging.getLogger(__name__)


StateT = TypeVar("StateT", bound=Mapping[str, Any])
NodeCallable = Callable[[dict[str, Any]], Any | Awaitable[Any]]


class ContextGraphRecorder:
    """Wrap LangGraph nodes so their execution is persisted as Context nodes.

    The graph state must declare the ``context_last_node_id`` key. Each wrapped
    node records a predecessor edge to the previously executed Context node.
    This is intentionally a sequential lineage helper; for fan-out/fan-in
    graphs, pass explicit predecessor IDs in a custom wrapper.
    """

    def __init__(
        self,
        run,
        *,
        state_key: str = "context_last_node_id",
        payload_factory: Callable[[str, Mapping[str, Any]], dict[str, Any]] | None = None,
    ) -> None:
        self.run = run
        self.state_key = state_key
        self.payload_factory = payload_factory or (
            lambda node_name, _state: {"framework": "langgraph", "graph_node": node_name}
        )

    def wrap_node(
        self,
        node_name: str,
        *,
        node_type: str | None = None,
    ) -> Callable[[NodeCallable], NodeCallable]:
        """Decorate a sync or async LangGraph node with Context tracking."""
        def decorator(func: NodeCallable) -> NodeCallable:
            @wraps(func)
            async def wrapped(state: dict[str, Any], *args: Any, **kwargs: Any) -> dict[str, Any]:
                predecessor_id = state.get(self.state_key)
                payload = self.payload_factory(node_name, state)
                node = await self.run.tracker.add_node(
                    node_type=node_type or node_name,
                    name=node_name,
                    payload=payload,
                    status=NodeStatus.RUNNING,
                    predecessors=[predecessor_id] if predecessor_id else [],
                )
                try:
                    result = func(state, *args, **kwargs)
                    if inspect.isawaitable(result):
                        result = await result
                    if result is None:
                        updates: dict[str, Any] = {}
                    elif isinstance(result, Mapping):
                        updates = dict(result)
                    else:
                        raise TypeError(
                            f"LangGraph node '{node_name}' must return a mapping or None; "
                            f"got {type(result).__name__}"
                        )
                except BaseException as exc:
                    # Preserve the original node exception even if the Run became
                    # terminal (for example, stale-run recovery won the race).
                    try:
                        await self.run.tracker.patch_node_payload(
                            node["id"],
                            {"error": f"{type(exc).__name__}: {exc}"},
                            status=NodeStatus.FAILED,
                        )
                    except Exception:
                        logger.exception(
                            "Could not persist LangGraph node failure for node %s",
                            node["id"],
                        )
                    raise
                await self.run.tracker.update_node(node["id"], status=NodeStatus.COMPLETED)
                updates[self.state_key] = node["id"]
                return updates

            return wrapped
        return decorator


def build_state_graph(state_schema: type, *, context_run=None):
    """Create a StateGraph builder, optionally with Context node recording.

    This small factory keeps the optional LangGraph dependency out of the SDK's
    core. Applications remain responsible for adding nodes and edges.
    """
    builder = StateGraph(state_schema)
    recorder = ContextGraphRecorder(context_run) if context_run is not None else None
    return builder, recorder


__all__ = ["ContextGraphRecorder", "StateGraph", "START", "END", "build_state_graph"]
