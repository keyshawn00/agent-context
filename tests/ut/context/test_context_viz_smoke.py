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
"""Smoke test for the mirrored pyvis trajectory HTML visualization."""

from __future__ import annotations

from agent_context.core.context.context import ContextFactory, ContextInitOptions
from agent_context.core.context.context_viz import show_trajectory_graph


def test_show_trajectory_graph_writes_nonempty_html(tmp_path) -> None:
    ContextFactory.clear_context()
    try:
        ctx = ContextFactory.get_context(
            user_id="viz-user",
            session_id="viz-session",
            run_id=0,
            sub_id=0,
            options=ContextInitOptions(workspace=str(tmp_path), config={}),
        )
        ctx.register_query(query="visualize me")
        ctx.register_node(
            node_type="Action",
            description="generator",
            predecessor_node=list(ctx.state.current_pt),
            edge_type="triggers",
            action="generator",
            params={},
            output="ok",
            success=True,
        )
        graph = ctx.get_trajectory(trimmed=False)

        out = tmp_path / "trajectory.html"
        show_trajectory_graph(trajectory=graph, output_html=str(out))

        assert out.exists()
        html = out.read_text(encoding="utf-8")
        assert "Query(query00000)" in html
        assert "generator" in html
        assert "<html" in html.lower()
    finally:
        ContextFactory.clear_context()
