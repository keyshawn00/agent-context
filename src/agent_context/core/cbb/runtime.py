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
"""Structural runtime placeholder for mirrored hooks.

The context closure treats the Flex runtime as a duck-typed collaborator
(``runtime.env``, ``runtime.llm(name)``, ``runtime.config_manager``). This
``Runtime`` name is preserved for import/annotation compatibility; host apps
may supply their own object.
"""

from __future__ import annotations

from typing import Any


class Runtime:  # pragma: no cover - compatibility marker
    """Permissive base marker; not instantiated by agent_context."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        for key, value in kwargs.items():
            setattr(self, key, value)


__all__ = ["Runtime"]
