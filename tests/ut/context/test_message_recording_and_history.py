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
"""Regression tests for record_message and history_writer round-trip.

These paths are central to ReAct/tool-calling NL2SQL agents but were previously
covered only by manual smoke during the extraction audit.
"""

from __future__ import annotations

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from agent_context.core.context.context import ContextFactory, ContextInitOptions
from agent_context.core.flex.hooks.history_writer import load_messages, save_messages
from agent_context.utils.messages_utils import record_message


def test_record_message_maps_ai_tool_call_and_tool_result(tmp_path) -> None:
    ContextFactory.clear_context()
    try:
        ctx = ContextFactory.get_context(
            user_id="audit",
            session_id="audit-record",
            run_id=0,
            sub_id=0,
            options=ContextInitOptions(workspace=str(tmp_path), config={}),
        )
        ctx.register_query(query="q")

        ai = AIMessage(
            content="",
            tool_calls=[
                {"name": "generator", "args": {"question": "q"}, "id": "call_1", "type": "tool_call"}
            ],
        )
        record_message(ctx, ai)

        assert "State(state00000)" in ctx.state.trajectory.nodes
        assert "Action(call_1)" in ctx.state.trajectory.nodes
        pending = ctx.get_IR_from_node(graph_node_label="Action(call_1)")
        assert pending.output == "Pending"
        assert pending.success is False

        record_message(ctx, ToolMessage(content="SELECT 1", tool_call_id="call_1", status="success"))

        done = ctx.get_IR_from_node(graph_node_label="Action(call_1)")
        assert done.output == "SELECT 1"
        assert done.success is True
    finally:
        ContextFactory.clear_context()


def test_history_writer_save_load_roundtrip(tmp_path) -> None:
    messages = [
        HumanMessage(content="hello"),
        AIMessage(content="", tool_calls=[{"name": "t", "args": {}, "id": "c1", "type": "tool_call"}]),
        ToolMessage(content="result", tool_call_id="c1", status="success"),
    ]
    save_messages("audit", "audit-history", messages, workspace=str(tmp_path), config={})
    loaded = load_messages("audit", "audit-history", workspace=str(tmp_path), config={})

    assert [type(m).__name__ for m in loaded] == ["HumanMessage", "AIMessage", "ToolMessage"]
    assert loaded[2].content == "result"
    assert loaded[1].tool_calls[0]["id"] == "c1"
