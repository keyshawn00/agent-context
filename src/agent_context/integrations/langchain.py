"""Async LangChain callback adapter for Agent Context.

Install with: pip install -e ".[integrations]"
The adapter stores metadata by default, not prompts or model/tool content.
"""
from __future__ import annotations

import asyncio
from typing import Any

from agent_context.core.enums import NodeStatus

try:
    from langchain_core.callbacks import AsyncCallbackHandler
except ImportError as exc:  # pragma: no cover - depends on optional extra
    raise ImportError(
        "LangChain callback integration requires the optional dependencies. "
        'Install them with: pip install "agent-context[integrations]"'
    ) from exc


class ContextCallbackHandler(AsyncCallbackHandler):
    """Persist LLM and Tool callback spans as Context nodes.

    ``capture_content`` is False by default to avoid unintentionally persisting
    prompts, SQL, tool arguments, credentials, or query results. Set it to True
    only after reviewing your application's data classification requirements.
    """

    def __init__(self, run, *, root_predecessor_id: str | None = None,
                 capture_content: bool = False, max_content_chars: int = 2000) -> None:
        self.run = run
        self.root_predecessor_id = root_predecessor_id
        self.capture_content = capture_content
        self.max_content_chars = max_content_chars
        self._nodes: dict[str, str] = {}
        self._lock = asyncio.Lock()

    @staticmethod
    def _key(run_id: Any) -> str:
        return str(run_id)

    def _content(self, value: Any) -> dict[str, Any]:
        if not self.capture_content:
            return {"content_captured": False}
        rendered = str(value)
        return {"content": rendered[: self.max_content_chars],
                "content_truncated": len(rendered) > self.max_content_chars}

    async def _start(self, run_id: Any, parent_run_id: Any, *, node_type: str,
                     name: str, payload: dict[str, Any]) -> None:
        parent_node_id = None
        async with self._lock:
            if parent_run_id is not None:
                parent_node_id = self._nodes.get(self._key(parent_run_id))
        parent_node_id = parent_node_id or self.root_predecessor_id
        node = await self.run.tracker.add_node(
            node_type=node_type,
            name=name,
            payload=payload,
            status=NodeStatus.RUNNING,
            predecessors=[parent_node_id] if parent_node_id else [],
        )
        async with self._lock:
            self._nodes[self._key(run_id)] = node["id"]

    async def _finish(self, run_id: Any, *, status: NodeStatus) -> None:
        async with self._lock:
            node_id = self._nodes.get(self._key(run_id))
        if node_id:
            await self.run.tracker.update_node(node_id, status=status)

    async def on_chat_model_start(self, serialized, messages, *, run_id,
                                  parent_run_id=None, tags=None, metadata=None,
                                  **kwargs: Any) -> None:
        payload = {"framework": "langchain", "kind": "chat_model",
                   "metadata_keys": sorted((metadata or {}).keys()), "tag_count": len(tags or []),
                   "content_captured": self.capture_content}
        if self.capture_content:
            payload.update(self._content(messages))
        await self._start(run_id, parent_run_id, node_type="LLMCall",
                          name="Chat model", payload=payload)

    async def on_llm_start(self, serialized, prompts, *, run_id,
                           parent_run_id=None, tags=None, metadata=None,
                           **kwargs: Any) -> None:
        payload = {"framework": "langchain", "kind": "llm",
                   "metadata_keys": sorted((metadata or {}).keys()), "tag_count": len(tags or []),
                   "content_captured": self.capture_content}
        if self.capture_content:
            payload.update(self._content(prompts))
        await self._start(run_id, parent_run_id, node_type="LLMCall",
                          name="LLM call", payload=payload)

    async def on_llm_end(self, response, *, run_id, **kwargs: Any) -> None:
        await self._finish(run_id, status=NodeStatus.COMPLETED)

    async def on_llm_error(self, error, *, run_id, **kwargs: Any) -> None:
        await self._finish(run_id, status=NodeStatus.FAILED)

    async def on_tool_start(self, serialized, input_str, *, run_id,
                             parent_run_id=None, tags=None, metadata=None,
                             **kwargs: Any) -> None:
        tool_name = (serialized or {}).get("name") or "Tool"
        payload = {"framework": "langchain", "kind": "tool",
                   "metadata_keys": sorted((metadata or {}).keys()), "tag_count": len(tags or []),
                   "content_captured": self.capture_content}
        if self.capture_content:
            payload.update(self._content(input_str))
        await self._start(run_id, parent_run_id, node_type="ToolCall",
                          name=str(tool_name), payload=payload)

    async def on_tool_end(self, output, *, run_id, **kwargs: Any) -> None:
        await self._finish(run_id, status=NodeStatus.COMPLETED)

    async def on_tool_error(self, error, *, run_id, **kwargs: Any) -> None:
        await self._finish(run_id, status=NodeStatus.FAILED)


__all__ = ["ContextCallbackHandler"]
