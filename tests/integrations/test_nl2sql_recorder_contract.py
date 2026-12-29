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
"""Contract tests for the mirrored NL2SQL context recorder + LangGraph glue.

These pin the integration surface consumed by the external Python LangGraph
NL2SQL/Text2SQL agent: Query start, per-stage ``triggers`` Action nodes, final
Response(SQL), JSON persistence on both success and failure, ContextVar
bind/reset, and the ``record_graph_stage`` decorator.
"""

from __future__ import annotations

import json
from collections.abc import Iterator

import networkx as nx
import pytest

from agent_context.agents.nl2sql.context_recorder import NL2SQLContextRecorder
from agent_context.core.context.context import ContextFactory
from agent_context.integrations.langgraph_nl2sql import record_graph_stage


@pytest.fixture(autouse=True)
def _clear_factory() -> Iterator[None]:
    ContextFactory.clear_context()
    yield
    ContextFactory.clear_context()


def _make_recorder(tmp_path, *, session_id: str = "contract-session") -> NL2SQLContextRecorder:
    recorder = NL2SQLContextRecorder.create(
        state={
            "workspace": str(tmp_path),
            "user_id": "contract-user",
            "session_id": session_id,
            "run_id": 0,
            "sub_id": 0,
        },
        question="查询销售额最高的商品",
        session_id=session_id,
        config={},
    )
    assert recorder is not None
    return recorder


def _load_persisted_graph(tmp_path):
    files = list((tmp_path / ".context").glob("Run*_Sub*.json"))
    assert len(files) == 1, f"expected one trajectory snapshot, got {files}"
    payload = json.loads(files[0].read_text(encoding="utf-8"))
    return files[0], nx.node_link_graph(payload, edges="edges")


def test_happy_path_records_query_stage_actions_response_and_persists(tmp_path) -> None:
    recorder = _make_recorder(tmp_path)
    token = recorder.bind()
    try:
        for stage in ("perceptor", "generator", "validator", "reflector"):
            recorder.record_action(node_name=stage, state={"sql": "SELECT 1"})
        recorder.finish(final_state={"sql": "SELECT product_name FROM sales"}, completed=True)
    finally:
        NL2SQLContextRecorder.reset(token)

    path, graph = _load_persisted_graph(tmp_path)
    labels = list(graph.nodes)

    assert labels[0] == "Query(query00000)"
    action_nodes = [n for n, data in graph.nodes(data=True) if data.get("node_type") == "Action"]
    assert [graph.nodes[n]["action"] for n in action_nodes] == [
        "perceptor",
        "generator",
        "validator",
        "reflector",
    ]
    assert any(n.startswith("Response(response") for n in labels)

    edges = list(graph.edges(data=True))
    stage_edges = [d.get("edge_type") for _u, _v, d in edges if d.get("edge_type") == "triggers"]
    assert len(stage_edges) == 4  # Query/previous-stage -> each recorded Action
    # The final Action -> Response edge is named by the edge-type inferrer.
    response_edges = [
        (u, v, d.get("edge_type"))
        for u, v, d in edges
        if v.startswith("Response(")
    ]
    assert len(response_edges) == 1
    # Snapshot is the dataagent-compatible node-link schema.
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["directed"] is True
    assert len(payload["nodes"]) == 6  # Query + 4 Actions + Response


def test_failed_run_still_persists_recorded_actions_without_response(tmp_path) -> None:
    recorder = _make_recorder(tmp_path, session_id="contract-failure")
    token = recorder.bind()
    try:
        recorder.record_action(node_name="generator", state={})
        recorder.record_action(node_name="validator", state={})
        recorder.finish(final_state={"error": "invalid sql"}, completed=False)
    finally:
        NL2SQLContextRecorder.reset(token)

    _path, graph = _load_persisted_graph(tmp_path)
    labels = list(graph.nodes)
    assert any(n.startswith("Query(") for n in labels)
    assert sum(1 for n, d in graph.nodes(data=True) if d.get("node_type") == "Action") == 2
    assert not any(n.startswith("Response(") for n in labels)


def test_record_graph_stage_decorator_records_after_sync_node(tmp_path) -> None:
    recorder = _make_recorder(tmp_path, session_id="contract-decorator")
    token = recorder.bind()
    try:

        @record_graph_stage("generator")
        def generator_node(state: dict) -> dict:
            return {"sql": "SELECT product FROM sales"}

        result = generator_node({"question": "q"})
        assert result == {"sql": "SELECT product FROM sales"}

        recorder.finish(final_state={"sql": "SELECT product_name FROM sales"}, completed=True)
    finally:
        NL2SQLContextRecorder.reset(token)

    _path, graph = _load_persisted_graph(tmp_path)
    recorded = [
        graph.nodes[n].get("action")
        for n in graph.nodes
        if graph.nodes[n].get("node_type") == "Action"
    ]
    assert recorded == ["generator"]
