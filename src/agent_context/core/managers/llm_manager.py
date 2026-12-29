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
"""Decoupled LLM manager compatibility shim.

The mirrored DataAgent context modules originally called
``llm_manager.get_default_llm()`` as a process-wide singleton. The extraction
keeps that call surface (so mirrored module names/imports stay intact) but makes
the LLM injectable via :func:`set_default_llm`. Context capabilities that do not
call an LLM (trajectory, IR CRUD, JSON persistence, message serialization,
rule-based compression) work without configuring one.
"""

from __future__ import annotations

from typing import Any


class _LLMManager:
    def __init__(self) -> None:
        self._llm: Any | None = None

    def set_default_llm(self, llm: Any | None) -> None:
        """Inject the default chat model (any object with ``invoke``/``ainvoke``)."""
        self._llm = llm

    def get_default_llm(self) -> Any:
        if self._llm is None:
            raise RuntimeError(
                "No default LLM is configured for agent_context. "
                "Pass an injected LLM to the calling component, or call "
                "agent_context.core.managers.llm_manager.llm_manager.set_default_llm(llm) "
                "(an object implementing invoke(messages) / ainvoke(messages))."
            )
        return self._llm


llm_manager = _LLMManager()

__all__ = ["llm_manager"]
