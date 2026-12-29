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
"""Minimal action-manager package shim for the extracted context closure.

The full DataAgent tool runtime (registry/schemas/tool execution) is out of
scope. The mirrored context/planner code only needs permissive schema types and
the static workspace allow-path parser, provided here with identical semantics.
"""

from __future__ import annotations

from agent_context.core.managers.action_manager.manager import ToolManager


class ParameterSchema(dict):
    """Permissive parameter schema placeholder (mapping-like)."""


class ToolSchema(dict):
    """Permissive tool schema placeholder (mapping-like)."""


__all__ = ["ParameterSchema", "ToolSchema", "ToolManager"]
