"""Optional rehearsal routes never grant live transport or accept unsupported scope."""
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import disconnected_lab
from app.live_lab_review import registered_route
from experiments.disconnected_lab import verification_kit_enabled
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
