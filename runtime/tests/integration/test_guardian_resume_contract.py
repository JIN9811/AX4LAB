"""Real Guardian producer and API paths with all transports isolated by the guard fixture."""
import os
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from orchestrator.state import OrchestratorState
from policies.guardian_gate import guardian_gate
from tests.integration.test_approval_dispatch_guards import api, isolated_process
from tests.integration.test_orchestrator_setup_loop import actual_controller
from tests.unit.test_langgraph_runtime import _approval_test_loop


@pytest.mark.parametrize("change", ["unchanged", "setup", "route", "rejected"])
def test_restored_guardian_review_requires_current_policy_and_exact_inputs(api, tmp_path, monkeypatch, change):
    client, app, controller, guard = api
    loop, state, agent, _ = _approval_test_loop(tmp_path)
    state.is_paused = True
    def evaluate(requires):
        return guardian_gate(state=loop._state, stage="design", phase="pre", agent="design_agent",
                             payload={"requires_human_approval": True} if requires else {})
    first = evaluate(True)
    assert first["decision"] == "require_human_approval"
    loop._record_guardian_gate_snapshot(first)
    loop._record_guardian_gate_snapshot(evaluate(True))
    checkpoint = tmp_path / "state.json"
    previous = os.environ.get("AX4LAB_GUARDIAN_RESTART_FIXTURE") if change == "unchanged" else None
    if previous:
        checkpoint = Path(previous)
    else:
        checkpoint.write_text(state.model_dump_json())
    restored = OrchestratorState.model_validate_json(checkpoint.read_bytes())
    loop._state = restored
    monkeypatch.setattr(controller, "_state", restored)
    monkeypatch.setattr(controller, "_new_execution_run_loop", lambda **kwargs: loop)
    monkeypatch.setattr(controller, "_plc_service_start_rejection", AsyncMock(return_value=None))
    base = f"/api/runs/{restored.run_id}"
    pending, = client.get(base + "/approvals").json()["pending"]
    resolve = f"{base}/approvals/{pending['approval_id']}/resolve"
    if change == "setup":
        restored.run_metadata["experimental_setup_snapshot"] = {"revision": 8}
    if change == "route":
        loop._graph_config.version = "3.9.0"
    if change == "rejected":
        assert client.post(resolve, json={"decision":"rejected"}).status_code == 200
        assert restored.stage.value == "error" and restored.is_paused
        return
    answer = client.post(resolve, json={"decision":"approved"})
    if change != "unchanged":
        assert answer.status_code == 409 and restored.is_paused and agent.run_count == 0
        loop._record_guardian_gate_snapshot(evaluate(True))
        fresh, = client.get(base + "/approvals").json()["pending"]
        assert pending["approval_id"] != fresh["approval_id"]
        return
    assert answer.status_code == 200 and restored.is_paused
    assert not client.get(base + "/approvals").json()["pending"]
    assert client.post(resolve, json={"decision":"approved"}).status_code == 404
    # A restored snapshot cannot manufacture the missing execution task.
    assert not client.post(base + "/resume").json()["ok"]
    monkeypatch.setattr(controller, "_planning_handoff_active", lambda: True)
    assert not client.post(base + "/resume").json()["ok"] and restored.is_paused
    loop._record_guardian_gate_snapshot(evaluate(False))
    assert client.post(base + "/resume").json()["ok"] and not restored.is_paused
    assert agent.run_count == 0 and guard.physical_call_count == 0


def test_module_consent_does_not_clear_an_independent_guardian_stop(api, tmp_path, monkeypatch):
    import asyncio
    client, _, controller, _ = api
    loop, state, agent, _ = _approval_test_loop(tmp_path)
    monkeypatch.setattr(controller, "_state", state)
    monkeypatch.setattr(controller, "_new_execution_run_loop", lambda **kwargs: loop)
    asyncio.run(loop.step())
    base = f"/api/runs/{state.run_id}/approvals"
    pending, = client.get(base).json()["pending"]
    stop = guardian_gate(state=state, stage="design", phase="pre", agent="design_agent",
                         payload={"safe_stop_recommended":True})
    loop._record_guardian_gate_snapshot(stop)
    assert client.post(f"{base}/{pending['approval_id']}/resolve", json={"decision":"approved"}).status_code == 200
    assert state.is_paused and agent.run_count == 0
