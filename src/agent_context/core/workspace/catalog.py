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
"""Workspace catalog path predicates used by context reference rewriting.

The upstream module also owns JSON-backed job/subagent catalogs coupled to the
DataAgent runtime. The extracted context closure only needs the pure
``is_framework_internal_artifact_path`` predicate, ported here with identical
semantics and the same marker constants.
"""

from __future__ import annotations

from pathlib import Path

from agent_context.utils.constants import INTERNAL_ARTIFACT_PATH_MARKERS


def is_framework_internal_artifact_path(path: str | Path) -> bool:
    """Whether ``path`` lies inside a session framework directory (not user output)."""
    raw = str(path or "").strip()
    if not raw:
        return False
    try:
        normalized = str(Path(raw).expanduser().resolve())
    except (OSError, ValueError):
        normalized = raw
    normalized = normalized.replace("\\", "/")
    if not normalized.endswith("/"):
        normalized = f"{normalized}/"
    return any(marker in normalized for marker in INTERNAL_ARTIFACT_PATH_MARKERS)


__all__ = ["is_framework_internal_artifact_path"]
