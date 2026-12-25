from agent_context.reporting import build_execution_report, format_execution_report


def sample_trajectory():
    return {
        "run_id": "run-123",
        "nodes": [
            {"node_type": "Question", "name": "understand_question", "status": "COMPLETED", "payload": {}},
            {"node_type": "SQLDraft", "name": "generate_sql", "status": "COMPLETED", "payload": {"sql": "SELECT 1"}},
            {"node_type": "SQLRepair", "name": "repair_sql", "status": "COMPLETED", "payload": {}},
            {"node_type": "SQLValidation", "name": "validate_sql", "status": "COMPLETED", "payload": {}},
        ],
        "edges": [{"source": "a", "target": "b"}],
        "events": [
            {"sequence": 1, "event_type": "NODE_CREATED", "payload": {}},
            {"sequence": 2, "event_type": "RUN_COMPLETED", "payload": {"answer": "Query returned 2 row(s).", "row_count": 2}},
        ],
    }


def test_build_execution_report_summarizes_trajectory_and_result():
    trajectory = sample_trajectory()
    report = build_execution_report(
        trajectory,
        {"answer": "Query returned 2 row(s).", "sql": "SELECT 1", "rows": [{"n": 1}, {"n": 2}]},
    )
    assert report["run_id"] == "run-123"
    assert report["status"] == "COMPLETED"
    assert report["node_count"] == 4
    assert report["edge_count"] == 1
    assert report["event_count"] == 2
    assert report["repair_count"] == 1
    assert report["row_count"] == 2
    assert len(report["execution_flow"]) == 4
    assert trajectory["nodes"][1]["payload"]["sql"] == "SELECT 1"


def test_format_execution_report_is_readable_and_keeps_repeated_steps():
    report = build_execution_report(sample_trajectory())
    rendered = format_execution_report(report)
    assert "Agent Execution Report" in rendered
    assert "COMPLETED" in rendered
    assert "SQLRepair" in rendered
    assert "Final SQL" in rendered
    assert rendered.count("SQLValidation") == 1
    assert "Query returned 2 row(s)." in rendered


def test_build_execution_report_maps_cancelled_run_status():
    trajectory = sample_trajectory()
    trajectory["events"][-1] = {
        "sequence": 2,
        "event_type": "RUN_CANCELLED",
        "payload": {},
    }
    report = build_execution_report(trajectory)
    assert report["status"] == "CANCELLED"
