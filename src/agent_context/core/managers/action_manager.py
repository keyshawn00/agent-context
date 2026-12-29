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
"""Minimal structural stand-ins for action-manager schema types.

The mirrored ``core/context/util.py`` only references these names under
``TYPE_CHECKING``. They are provided as permissive placeholders so the import
path exists without pulling in the DataAgent tool runtime.
"""

from __future__ import annotations

from typing import Any


class ParameterSchema(dict):
    """Permissive parameter schema placeholder (mapping-like)."""


class ToolSchema(dict):
    """Permissive tool schema placeholder (mapping-like)."""


__all__ = ["ParameterSchema", "ToolSchema"]
