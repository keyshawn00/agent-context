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
"""Workspace allow-path helpers (decoupled equivalent of the DataAgent helper).

Only the read-only roots consumed by the context trajectory editor are needed.
The mirrored DataAgent implementation reads ``WORKSPACE.allow_path`` from the
YAML-derived settings mapping; this port keeps the same input contract and is
safe to extend to the full upstream logic later.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def effective_workspace_allow_paths(settings: Mapping[str, Any] | None) -> list[str]:
    """Return configured extra read-only allow paths from a settings mapping."""
    if not isinstance(settings, Mapping):
        return []
    workspace = settings.get("WORKSPACE", {})
    if not isinstance(workspace, Mapping):
        return []
    raw = workspace.get("allow_path")
    if raw is None:
        raw = workspace.get("allow_paths", [])
    if isinstance(raw, str):
        return [raw] if raw.strip() else []
    if isinstance(raw, (list, tuple)):
        return [str(item) for item in raw if str(item).strip()]
    return []


__all__ = ["effective_workspace_allow_paths"]
