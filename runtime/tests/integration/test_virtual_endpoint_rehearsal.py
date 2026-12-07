"""Exercise the opt-in MPa rehearsal end to end without a worker or equipment."""
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from orchestrator.experimental_setup import SetupStore
from orchestrator.state import Mode


GOAL = "Maximize airless tire compression strength to at least 4 MPa"
BASE = "/api/planning/offline-cycle"


@pytest.fixture
def workspace(tmp_path):
    from app import offline_airless_api

    setup_path = tmp_path / "setup"
    setup_path.mkdir()
    setup = SetupStore(setup_path, "session")
    block = setup.ensure_block("research.goal", "orchestrator_agent", {})["block"]
    draft = setup.propose(block["block_id"], block["revision"], {"research.goal": GOAL}, "goal")
    setup.confirm(draft["proposal_id"], draft["block_revision"], "confirmed-goal", "next_run")
    controller = SimpleNamespace(
        _setup_store=lambda: setup, _planning_session_id="session",
        _state=SimpleNamespace(run_id="test-run", mode=Mode.TEST),
        _deps=SimpleNamespace(run_root=tmp_path / "runs"),
    )
    app = FastAPI()
    app.include_router(offline_airless_api.make_router(lambda: controller))
    return TestClient(app), controller, setup


def test_rehearsal_does_not_create_state_outside_the_attested_namespace(workspace, monkeypatch):
    monkeypatch.delenv("ATR_SANDBOX_HOST_NAMESPACES", raising=False)
    client, controller, _ = workspace
    response = client.post(BASE + "/review", json={"session_id": "session", "strategy": "multi_fidelity_bo"})
    assert response.status_code == 403
    assert not controller._deps.run_root.exists()


def test_confirmed_route_runs_once_on_recording_only_sources(workspace, monkeypatch):
    from app import offline_airless_api
    from orchestrator import offline_airless_cycle

    monkeypatch.setattr(offline_airless_api, "require_boundary", lambda: None)
    monkeypatch.setattr(offline_airless_cycle, "require_boundary", lambda: None)
    client, controller, setup = workspace
    controller._state.mode = Mode.LIVE
    assert client.post(BASE + "/review", json={"session_id": "session", "strategy": "multi_fidelity_bo"}).status_code == 409
    controller._state.mode = Mode.TEST
    assert client.post(BASE + "/review", json={"session_id": "other", "strategy": "multi_fidelity_bo"}).status_code == 403
    reviewed = client.post(BASE + "/review", json={"session_id": "session", "strategy": "multi_fidelity_bo"})
    assert reviewed.status_code == 200, reviewed.text
    reference = {"session_id": "session", "digest": reviewed.json()["digest"]}
    assert client.post(BASE + "/run", json=reference).status_code == 409
    assert client.post(BASE + "/approve", json=reference).status_code == 200
    response = client.post(BASE + "/run", json=reference)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["trace"] == ["fem", "utm", "select", "sample", "recommend"]
    assert result["provenance"] == "synthetic_rehearsal"
    assert result["dispatch"]["transmitted"] is False
    import json
    command = json.loads(result["dispatch"]["serialized"])
    assert command["runtime_mode"] == "test" and command["force_live_bridge"] is False
    assert command["confirm_setup_gui_execute"] is False
    assert "token" not in command and "host" not in command
    assert result["used_budget"] <= 11
    assert client.post(BASE + "/run", json=reference).json() == result

    block = setup.snapshot()["blocks"][0]
    changed = setup.propose(
        block["block_id"], block["revision"], {"research.goal": GOAL.replace("4", "5")}, "next-goal",
    )
    setup.confirm(changed["proposal_id"], changed["block_revision"], "confirmed-change", "next_run")
    assert client.post(BASE + "/run", json=reference).status_code == 409
