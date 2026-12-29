# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
# http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
# ============================================================================
"""LangGraph integration glue for the mirrored NL2SQL context recorder.

The upstream DataAgent NL2SQL agent records each pipeline stage through a
``post_hook`` attached to its proprietary ``BaseNode``. Native LangGraph nodes
do not have that hook, so this module provides a small decorator that records a
thin ``Action`` context node after a graph stage completes successfully.

The recorder is resolved either explicitly or from the context variable set by
``NL2SQLContextRecorder.bind()``, so graph code does not need to thread the
recorder through graph state.
"""

from __future__ import annotations

import functools
import inspect
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from agent_context.agents.nl2sql.context_recorder import (
    NL2SQLContextRecorder,
    _CURRENT_RECORDER,
)

__all__ = ["record_graph_stage", "resolve_recorder"]


def resolve_recorder(recorder: NL2SQLContextRecorder | None = None) -> NL2SQLContextRecorder | None:
    """Return the explicit recorder or the ContextVar-bound one."""
    if recorder is not None:
        return recorder
    return _CURRENT_RECORDER.get()


def _record(recorder: NL2SQLContextRecorder | None, node_name: str, state: Any) -> None:
    if recorder is None:
        return
    try:
        recorder.record_action(node_name=node_name, state=state if isinstance(state, Mapping) else {})
    except Exception:  # noqa: BLE001 - recording must never break the agent graph
        # The mirrored recorder already swallows persistence errors internally;
        # this guard protects against unexpected signature/state issues.
        from loguru import logger

        logger.exception("[agent_context] failed to record graph stage '{}'", node_name)


def record_graph_stage(
    node_name: str,
    recorder: NL2SQLContextRecorder | None = None,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Decorate a LangGraph sync/async node to record an ``Action`` after success.

    The recorded node mirrors ``NL2SQLContextRecorder.record_action`` semantics
    (``action=<node_name>``, empty params/output, ``success=True``, edge type
    ``triggers``). It records only the stage name; rich SQL/result payloads are
    written explicitly via ``context.register_node`` / ``modify_node`` or
    ``record_message``.

    Args:
        node_name: Stage name persisted as the Action's ``action`` field
            (for example ``"generator"`` / ``"validator"``).
        recorder: Explicit recorder. When omitted the bound
            ``_CURRENT_RECORDER`` context variable is used.
    """

    def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
        if inspect.iscoroutinefunction(func):

            @functools.wraps(func)
            async def async_wrapper(state: Mapping[str, Any], *args: Any, **kwargs: Any) -> Any:
                result = await func(state, *args, **kwargs)
                active = resolve_recorder(recorder)
                # LangGraph nodes return a partial state update; prefer it for
                # the in-memory latest-state snapshot, fall back to full state.
                _record(active, node_name, result if isinstance(result, Mapping) else state)
                return result

            return async_wrapper

        @functools.wraps(func)
        def sync_wrapper(state: Mapping[str, Any], *args: Any, **kwargs: Any) -> Any:
            result = func(state, *args, **kwargs)
            active = resolve_recorder(recorder)
            _record(active, node_name, result if isinstance(result, Mapping) else state)
            return result

        return sync_wrapper

    return decorator
