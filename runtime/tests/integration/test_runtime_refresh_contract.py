"""Opening a workspace and polling its event window are observational operations."""

import pytest
from fastapi.testclient import TestClient

from tests.integration.test_orchestrator_setup_loop import actual_controller


@pytest.fixture
def api(handoff_no_external, actual_controller, monkeypatch):
    controller, guard = actual_controller
    import app.bootstrap as bootstrap
    monkeypatch.setattr(bootstrap, "load_runtime", lambda: controller)
    from app import main
    monkeypatch.setattr(main, "controller", controller)
    yield TestClient(main.app), controller
    assert guard.physical_call_count == 0


@pytest.mark.parametrize("page", ["/live", "/planning"])
def test_page_refresh_preserves_run_and_conversation(api, page):
    from orchestrator.state import Mode, Stage

    client, controller = api
    state = controller._state
    state.mode, state.stage, state.is_paused = Mode.TEST, Stage.EQUIPMENT, True
    state.active_goal = "Measure peak load"
    state.run_metadata.update(runtime_approvals={"pinned": {"status": "pending"}},
                              equipment_receipt={"outcome": "unknown", "attempt": 2})
    controller._record_planning_message({"role": "operator", "content": "Keep this conversation"})
    before = controller.planning_snapshot()
    original = state.model_dump(mode="json")
    for _ in range(2):
        response = client.get(page, params={"fresh": "1", "goal": "Other goal", "backend": "openai"})
        assert response.status_code == 200
        after = controller.planning_snapshot()
        assert after["planning_session_id"] == before["planning_session_id"]
        assert after["messages"] == before["messages"]
        assert after["runtime"] == before["runtime"]
        assert state.model_dump(mode="json") == original


@pytest.mark.asyncio
async def test_run_event_window_preserves_execution_contract_and_order(api):
    from agents.execution_graph import CompiledExecutionEdge, EXECUTION_TRACE_SCHEMA

    client, controller = api
    run = controller._state.run_id
    url = f"/api/runs/{run}/events"
    edge = CompiledExecutionEdge(source="review", target="store", on="accepted", kind="execution")
    base = {"schema": EXECUTION_TRACE_SCHEMA, "graph_revision": "a"*64, "invocation_id": "try-1",
            "loop_index": 2, "run_id": run, "module_id": "analysis"}
    for sequence, (owner, name) in enumerate([(run, "graph.started"), ("other-run", "node.started"),
                                               (run, "edge.traversed"), (run, "node.completed")]):
        payload = {**base, "run_id": owner, "node_id": str(sequence)}
        if name == "edge.traversed":
            payload["edge"] = {**edge.describe(), "unrelated": "private detail"}
        await controller.emit_runtime_event(run_id=owner, event_type="execution."+name,
                                            message=name, payload=payload)
    full = client.get(url).json()["events"]
    recent = client.get(url, params={"limit": 2}).json()["events"]
    assert recent == full[-2:]
    assert [event["payload"]["node_id"] for event in recent] == ["2", "3"]
    assert recent[0]["payload"]["edge"] == edge.describe()
    assert all(all(event["payload"][k] == v for k, v in base.items()) for event in recent)
    assert len(client.get(url+"?limit=1").json()["events"]) == 1
    assert client.get(url+"?limit=0").status_code == 422
    assert client.get("/api/runs/not-this-run/events?limit=1").status_code == 404
    assert client.get("/api/events/recent").json()["events"][-3]["run_id"] == "other-run"


@pytest.mark.asyncio
async def test_compiled_owner_trace_reaches_both_event_views(api):
    from agents.execution_graph import compile_execution_graph, run_execution_graph
    from tests.unit.test_agent_execution_graph import _catalog, _graph

    client, controller = api
    calls = []
    graph = compile_execution_graph(_graph(), _catalog(calls))
    queue = controller.subscribe()
    run = controller._state.run_id
    try:
        await run_execution_graph(graph, controller._state, None, emit=controller._emit_agent_execution_event,
                                  invocation={"run_id": run, "loop_index": 3, "invocation_id": "try-2"})
        buffered = client.get(f"/api/runs/{run}/events?limit=40").json()["events"]
        streamed = []
        while not queue.empty():
            streamed.append(queue.get_nowait())
        assert buffered == streamed
        assert calls == ["a", "b"]
        assert all(event["payload"]["graph_revision"] == graph.revision for event in buffered)
        edge = next(event for event in buffered if event["type"] == "execution.edge.traversed")
        assert edge["payload"]["edge"] == graph.edge("a", "next").describe()
    finally:
        controller.unsubscribe(queue)


def test_fresh_controller_restores_paused_printer_checkpoint_from_exited_writer(tmp_path, request):
    import json
    import subprocess
    import sys
    from orchestrator.state import OrchestratorState, Stage

    root = tmp_path / "runs"
    run_id = "saved-printer-run"
    run = root / run_id
    artifact = run / "fixture.gcode"
    run.mkdir(parents=True)
    artifact.write_text("; inert checkpoint fixture\n")
    specimen = {"specimen_id": "tire-a", "slicer_result": {"sliced_artifact_path": str(artifact)},
                "print_result": {"post_publish_status": {"status": "printing", "task_id": "job-a"}}}
    result = run / "runtime/loops/loop-000001/specimen_agent/attempt-000001/result.json"
    result.parent.mkdir(parents=True)
    result.write_text(json.dumps({"data": {"specimen_result": specimen}}))
    state = OrchestratorState(run_id=run_id, experiment_id="experiment-a", active_session_id="session-a",
                              stage=Stage.SPECIMEN, current_experiment_spec={"specimen_id": "tire-a"},
                              retry_counters={"specimen": 1}, run_metadata={"specimen_result": specimen,
                              "runtime_approvals": {"plan-a": {"status": "pending"}}})
    transcript = run / "live_planning_transcript.jsonl"
    message = {"role": "orchestrator", "ok": False, "content": "printer completion wait timed out: fixture"}
    transcript.write_text(json.dumps(message) + "\n")
    planning = {"planning_session_id": "session-a", "transcript_path": str(transcript), "messages": [message]}
    data = [{"is_running": False, "state": state.model_dump(mode="json")}, planning, str(root), run_id]
    writer = subprocess.run(
        [sys.executable, "-c", "import json, sys; from pathlib import Path; "
         "from app.printer_wait_recovery import save_checkpoint; "
         "state, plan, root, run = json.load(sys.stdin); save_checkpoint(state, plan, Path(root), run)"],
        input=json.dumps(data), capture_output=True, text=True, timeout=20)
    assert writer.returncode == 0, writer.stderr

    client, controller = request.getfixturevalue("api")
    response = client.post(f"/api/runs/{run_id}/recovery/restore-printer-wait")
    assert response.status_code == 200, response.text
    assert response.json()["actuation_performed"] is False
    assert response.json()["task_id"] == "job-a"
    assert client.get("/live?fresh=1").status_code == 200
    restored = controller._state
    assert restored.run_id == run_id and restored.is_paused and restored.stage == state.stage
    assert restored.retry_counters == state.retry_counters
    assert restored.run_metadata["runtime_approvals"] == state.run_metadata["runtime_approvals"]
    assert restored.run_metadata["printer_wait_recovery"]["task_id"] == "job-a"
    assert restored.run_metadata["specimen_result"] == specimen
    assert client.get("/api/planning/session").json()["messages"][-1]["content"] == message["content"]
    assert client.post(f"/api/runs/{run_id}/recovery/restore-printer-wait").status_code == 409
