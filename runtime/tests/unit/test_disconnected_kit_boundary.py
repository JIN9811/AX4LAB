"""Optional rehearsal routes never grant live transport or accept unsupported scope."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.templating import Jinja2Templates
from fastapi.testclient import TestClient

from app import disconnected_lab
from app.live_lab_review import registered_route
from experiments.disconnected_lab import verification_kit_enabled
from experiments.disconnected_lab import adapters, cycle
from experiments.job_queue import DeviceJobQueue
from orchestrator.state import Mode


def test_kit_requires_os_attestation_even_when_requested(monkeypatch):
    monkeypatch.setenv("AX4LAB_DISCONNECTED_LAB", "1")
    monkeypatch.delenv("ATR_SANDBOX_HOST_NAMESPACES", raising=False)
    assert verification_kit_enabled() is False


def test_router_never_admits_rehearsal_in_a_live_run(tmp_path, monkeypatch):
    monkeypatch.setattr(disconnected_lab, "require_boundary", lambda: None)
    owner = SimpleNamespace(
        _state=SimpleNamespace(run_id="fixture", mode=Mode.LIVE, experiment_id="synthetic",
                               active_session_id=None, run_metadata={}),
        _deps=SimpleNamespace(run_root=tmp_path),
    )
    app = FastAPI()
    app.include_router(disconnected_lab.make_router(lambda: owner, None))
    response = TestClient(app).post(
        "/api/runs/fixture/disconnected-lab/review",
        json={"goal": "Synthetic measurement", "specimen_id": "sample", "route": registered_route().model_dump()},
    )
    assert response.status_code == 409
    assert "test mode" in response.json()["detail"]
    assert not list(tmp_path.iterdir())


def test_router_holds_an_unsupported_research_scope_without_writing(tmp_path, monkeypatch):
    monkeypatch.setattr(disconnected_lab, "require_boundary", lambda: None)
    owner = SimpleNamespace(
        _state=SimpleNamespace(run_id="fixture", mode=Mode.TEST),
        _deps=SimpleNamespace(run_root=tmp_path),
    )
    app = FastAPI()
    app.include_router(disconnected_lab.make_router(lambda: owner, None))
    response = TestClient(app).post(
        "/api/runs/fixture/disconnected-lab/approve",
        json={"digest": "a" * 64, "branch_scope_sha256": "b" * 64},
    )
    assert response.status_code == 409
    assert "scope" in response.json()["detail"]
    assert not list(tmp_path.iterdir())


def test_b601_inspection_without_attestation_refuses_before_reading_evidence(tmp_path, monkeypatch):
    monkeypatch.delenv("ATR_SANDBOX_HOST_NAMESPACES", raising=False)
    def current():
        raise AssertionError("Runtime context must not be opened before OS attestation")

    app = FastAPI()
    app.include_router(disconnected_lab.make_router(current, None))
    response = TestClient(app).get(
        "/api/runs/fixture/disconnected-lab/workcell-observations",
        params={"stage": "b601-transfer", "route_digest": "a" * 64, "receipt_sha256": "b" * 64},
    )
    assert response.status_code == 403
    assert not list(tmp_path.iterdir())


def test_b601_inspection_needs_completed_approval_evidence(tmp_path, monkeypatch):
    monkeypatch.setattr(disconnected_lab, "require_boundary", lambda: None)
    owner = SimpleNamespace(
        _state=SimpleNamespace(run_id="fixture", mode=Mode.TEST),
        _deps=SimpleNamespace(run_root=tmp_path),
    )
    app = FastAPI()
    app.include_router(disconnected_lab.make_router(lambda: owner, None))
    response = TestClient(app).get(
        "/api/runs/fixture/disconnected-lab/workcell-observations",
        params={"stage": "b601-transfer", "route_digest": "a" * 64, "receipt_sha256": "b" * 64},
    )
    assert response.status_code == 409
    assert not list(tmp_path.iterdir())


def test_approved_rehearsal_pauses_for_mass_then_preserves_source_lineage(tmp_path, monkeypatch):
    # The route/receipts, queue, CAS fixture, and curve parser are real; only
    # the isolated printer/model boundary uses local deterministic doubles.
    monkeypatch.setattr(disconnected_lab, "require_boundary", lambda: None)
    monkeypatch.setattr(cycle, "require_boundary", lambda: None)
    monkeypatch.setattr(adapters, "print_fixture", lambda *args: {"stage_receipt": "VIRTUAL_BAMBU_READY"})

    def record_transfer(run, specimen, commands):
        goals = {}
        for side in ("left", "right"):
            command_id = f"{run}-{specimen}-{side}"
            wire = json.dumps({"id": command_id, "side": side})
            commands.call("b601", "b601.transfer", "recorded_command", lambda: wire, command_id=command_id)
            goals[side] = {"job_id": commands.jobs[-1]["job_id"], "serialized_owner_json": wire}
        return {"recorded_goals": goals, "transmitted": False}

    monkeypatch.setattr(adapters, "transfer_fixture", record_transfer)
    events = []

    async def emit(**event):
        events.append(event)

    owner = SimpleNamespace(
        _state=SimpleNamespace(run_id="fixture", mode=Mode.TEST, experiment_id="synthetic",
                               active_session_id=None, run_metadata={}),
        _deps=SimpleNamespace(run_root=tmp_path, agent_context=SimpleNamespace(
            tools=SimpleNamespace(device_job_queue=DeviceJobQueue()),
        )),
        _logger_bundle=SimpleNamespace(json_log_path=tmp_path / "fixture" / "structured.jsonl"),
        emit_runtime_event=emit,
    )
    app = FastAPI()
    templates = Jinja2Templates(directory=Path(__file__).resolve().parents[2] / "web" / "templates")
    app.include_router(disconnected_lab.make_router(lambda: owner, templates))
    client = TestClient(app)
    path = "/api/runs/fixture/disconnected-lab"
    plan = client.post(path + "/review", json={
        "goal": "Synthetic measurement", "specimen_id": "sample", "route": registered_route().model_dump(),
    })
    assert plan.status_code == 200, plan.text
    assert "workcell-observations" not in client.get(path + "/trace").text
    reference = {"digest": plan.json()["digest"]}
    assert client.post(path + "/run", json=reference).status_code == 409
    assert client.post(path + "/approve", json=reference).status_code == 200
    result = client.post(path + "/run", json=reference)
    assert result.status_code == 200, result.text
    assert result.json()["status"] == "waiting_mass"
    trace = client.get(path + "/trace")
    assert trace.status_code == 200, trace.text
    receipt = result.json()["completed"]["b601-transfer"]
    assert f"workcell-observations?stage=b601-transfer&amp;route_digest={reference['digest']}&amp;receipt_sha256={receipt}" in trace.text
    mass = {"run_id": "fixture", "specimen_id": "sample", "cycle": 1, "unit": "g",
            "tare": [10] * 3, "gross": [22.5] * 3}
    assert client.post(path + "/resume", json={**reference, "mass": mass, "mass_attempt": 2}).status_code == 409
    complete = client.post(path + "/resume", json={**reference, "mass": mass, "mass_attempt": 1})
    assert complete.status_code == 200, complete.text
    assert complete.json()["status"] == "complete"
    provenance = client.get(path + "/provenance")
    assert provenance.status_code == 200, provenance.text
    assert provenance.json()["mass"]["kg"] == pytest.approx(0.0125)
    assert provenance.json()["utm"]["mass_receipt"] == provenance.json()["mass"]["receipt"]
    completed_events = [event["payload"]["module_id"] for event in events if event["event_type"] == "lab.stage.completed"]
    assert completed_events == ["x2d.prepare", "b601.transfer", "cas.mass", "qm100te.compression"]
