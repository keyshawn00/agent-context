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
"""Resolve a Context from Flex/LangGraph state identifiers (extracted equivalent).

Mirrors DataAgent ``core/flex/utils/context_from_state.py`` behavior using the
mirrored ``ContextFactory``. The optional ``runtime.config_manager`` path is
supported through ``build_context_init_options`` when a duck-typed config
manager is supplied; otherwise a workspace/config-less Context is returned.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from loguru import logger

from agent_context.core.context.context import Context, ContextFactory, build_context_init_options


def get_context_for_flex_state(
    state: Mapping[str, Any],
    runtime: Any = None,
    *,
    swallow_errors: bool = False,
) -> Context | None:
    try:
        user_id = str(state.get("user_id", "") or "")
        session_id = str(state.get("session_id", "") or "")
        if not user_id or not session_id:
            return None
        run_id = int(state.get("run_id", 0) or 0)
        sub_id = int(state.get("sub_id", 0) or 0)
        options = None
        cm = getattr(runtime, "config_manager", None)
        if cm is not None:
            try:
                options = build_context_init_options(cm)
            except Exception:
                options = None
        return ContextFactory.get_context(
            user_id=user_id,
            session_id=session_id,
            run_id=run_id,
            sub_id=sub_id,
            options=options,
        )
    except Exception as exc:  # noqa: BLE001
        if swallow_errors:
            logger.debug("get_context_for_flex_state swallowed: {}", exc)
            return None
        raise


__all__ = ["get_context_for_flex_state"]
