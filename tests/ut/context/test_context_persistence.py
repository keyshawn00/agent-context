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
import json

import networkx as nx
import pytest

from agent_context.core.context.context import ContextFactory, ContextInitOptions


class TestContextPersistence:
    def setup_method(self) -> None:
        ContextFactory.clear_context()

    def teardown_method(self) -> None:
        ContextFactory.clear_context()

    def test_persist_to_json_writes_single_trajectory_file(self, tmp_path) -> None:
        options = ContextInitOptions(workspace=tmp_path)
        ctx = ContextFactory.get_context(
            user_id="u1",
            session_id="s1",
            run_id=0,
            sub_id=0,
            options=options,
        )
        ctx.register_query(query="hello", additional_files=[])
        ctx.register_node(
            node_type="Action",
            description="do something",
            action="Tool(x)",
            params={},
            output="ok",
            success=True,
            predecessor_node=[ctx.initial_pt or "Query(query00000)"],
        )

        path = ctx.persist_to_json()
        assert path.endswith("Run0_Sub0.json")

        context_dir = tmp_path / ".context"
        json_files = list(context_dir.glob("*.json"))
        assert json_files == [context_dir / "Run0_Sub0.json"]

        data = json.loads((context_dir / "Run0_Sub0.json").read_text(encoding="utf-8"))
        graph = nx.node_link_graph(data=data, edges="edges")
        assert graph.number_of_nodes() >= 2

    @pytest.mark.parametrize("restore_before_query", [True, False])
    def test_restore_previous_runs_from_trajectory_json(self, tmp_path, restore_before_query: bool) -> None:
        options = ContextInitOptions(workspace=tmp_path)

        run0 = ContextFactory.get_context(
            user_id="u1",
            session_id="s1",
            run_id=0,
            sub_id=0,
            options=options,
        )
        run0.register_query(query="turn 0", additional_files=[])
        run0.register_node(
            node_type="Response",
            description="answer 0",
            predecessor_node=list(run0.state.current_pt),
            response="answer 0",
            reasoning_content="",
        )
        run0.persist_to_json()
        ContextFactory.clear_context()

        run1 = ContextFactory.get_context(
            user_id="u1",
            session_id="s1",
            run_id=1,
            sub_id=0,
            options=options,
        )
        if restore_before_query:
            run1.restore_previous_runs(user_id="u1", session_id="s1", current_run_id=1, sub_id=0)

        # register_query auto-restores when necessary, so both call orders must
        # allocate a fresh label and bridge the previous Response to this Query.
        query_node = run1.register_query(query="turn 1", additional_files=[])
        run1.restore_previous_runs(user_id="u1", session_id="s1", current_run_id=1, sub_id=0)

        assert query_node == "Query(query00001)"
        assert run1.get_IR_from_node(graph_node_label=query_node).run_id == 1
        assert 0 in run1.get_all_historical_trajectories()
        assert run1.get_all_historical_trajectories()[0].number_of_nodes() == 2

        merged = run1.get_trajectory(trimmed=False)
        assert merged.number_of_nodes() == 3
        edge = merged.get_edge_data("Response(response00000)", query_node)
        assert edge is not None
        assert edge["edge_type"] == "continues_to"

    def test_persist_to_json_uses_custom_context_dir(self, tmp_path) -> None:
        workspace = tmp_path / "ws"
        options = ContextInitOptions(
            workspace=workspace,
            config={"WORKSPACE_POLICY": {"layout": {"context_dir": "trajectories"}}},
        )
        ctx = ContextFactory.get_context(
            user_id="u1",
            session_id="s1",
            run_id=0,
            sub_id=0,
            options=options,
        )
        ctx.register_query(query="hello", additional_files=[])
        ctx.persist_to_json()

        assert (workspace / "trajectories" / "Run0_Sub0.json").exists()
