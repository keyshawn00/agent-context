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
"""Tool manager compatibility surface used by mirrored planner/context code."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any


class ToolManager:
    """Subset of the DataAgent ToolManager consumed by the context closure."""

    @staticmethod
    def workspace_allow_path_list(config: Mapping[str, Any]) -> list[str]:
        """Parse ``WORKSPACE.allow_path`` — absolute read-only path list."""
        workspace_cfg = config.get("WORKSPACE") if isinstance(config, Mapping) else None
        if not isinstance(workspace_cfg, Mapping):
            return []
        raw = workspace_cfg.get("allow_path")
        if raw is None:
            return []
        if isinstance(raw, (str, bytes)):
            raise ValueError(
                "WORKSPACE.allow_path must be a list of absolute path strings, not a single string."
            )
        if not isinstance(raw, Sequence):
            raise ValueError("WORKSPACE.allow_path must be a list of absolute path strings.")
        out: list[str] = []
        for item in raw:
            s = str(item).strip()
            if s:
                out.append(s)
        return out


__all__ = ["ToolManager"]
