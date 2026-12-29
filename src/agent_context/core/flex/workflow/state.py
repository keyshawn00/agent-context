# Apache-2.0
"""Flex state type placeholder.

The mirrored context hooks only use state as a ``Mapping``/dict; preserving the
``FlexState`` name keeps upstream imports working without pulling LangGraph
state schemas or DataAgent runtime fields.
"""

from __future__ import annotations

from typing import Any

FlexState = dict[str, Any]

__all__ = ["FlexState"]
