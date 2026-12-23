"""Connect dispatch, the installed Windows response builder and the audit with no I/O to a worker."""

import pytest

from app.routes.utm_checklist import _windows_utm_evidence_audit_from_raw_result
from device_bridges.windows_pyautogui.dispatch import send_once
from tests.unit.test_windows_pyautogui_bridge_server_helper import _load_helper_module
from utils.equipment_runtime_service import EquipmentRuntimeService
from utils.utm_audit import PROOF_FIELDS


@pytest.fixture
def dispatch_receipt(tmp_path, monkeypatch):
    monkeypatch.setenv("WINDOWS_PYAUTOGUI_BRIDGE_ARTIFACT_ROOT", str(tmp_path / "worker"))
    worker = _load_helper_module()
    store = EquipmentRuntimeService(tmp_path / "dispatch")
    command = {
        "sequence_id": "seq-1", "program_id": "utm_compression_start_v1",
        "run_id": "run-1", "specimen_id": "sample-1", "command": "시험 요청",
        "options": {"unit": "mm", "speed": 50.0}, "operator_token": "fixture-private",
    }
    row = {"path": "/execute", "auth_ok": True, "audit_kind": "execute_payload",
           **worker._request_audit_event_from_payload(command)}
    log = {"path": "request-log.jsonl", "event_count": 1, "events": [row]}
    calls = []

    def response():
        calls.append(1)
        return worker._utm_success_response(
            sequence_id=command["sequence_id"], program_id=command["program_id"],
            artifact={"sha256": "a" * 64, "size_bytes": 42, "row_count_probe": 2, "columns_probe": []},
            windows_path="fixture.csv", trace=[], save_method="fixture", simulated=True)

    def dispatch():
        return send_once(store, "live", "utm_windows_v1", "fixture", command, response)

    result = dispatch()
    assert result["ok"] is True and len(calls) == 1
    duplicate = dispatch()
    assert duplicate["dispatch_replayed"] is True and duplicate["execution_id"] == result["execution_id"]
    assert len(calls) == 1
    return {**result, "request_audit_log": log}, row


def test_local_dispatch_and_authenticated_worker_payload_match_same_test(dispatch_receipt):
    result, row = dispatch_receipt
    audit = _windows_utm_evidence_audit_from_raw_result(result, run_id="run-1")
    proof = audit["request_audit_log"]
    assert proof["ok"] is True, proof["execute_identity_detail"]
    assert proof["execute_event_seen"] and proof["execute_identity_present"]
    assert proof["execute_identity_detail"]["matched_event"] == {k: v for k, v in row.items() if k in PROOF_FIELDS}
    assert proof["execute_identity_detail"]["expected"] == {
        key: row[key] for key in ("run_id", "specimen_id", "sequence_id", "program_id", "payload_sha256")}
    assert "fixture-private" not in str(result)
    # Matching a command does not make the mock measurement eligible for analysis.
    assert not audit["proof_ready"]


@pytest.mark.parametrize("field,wrong", [
    ("auth_ok", False), ("path", "/request-log"), ("program_id", "other"),
    ("sequence_id", "seq-2"), ("run_id", "another-run"), ("specimen_id", "another-sample"),
    ("payload_sha256", "b" * 64), ("audit_kind", "execute_result"),
])
def test_dispatch_rejects_different_worker_request(dispatch_receipt, field, wrong):
    result, row = dispatch_receipt
    row[field] = wrong
    audit = _windows_utm_evidence_audit_from_raw_result(result, run_id="run-1")
    assert not audit["request_audit_log"]["ok"]


@pytest.mark.parametrize("updates", [
    {"run_id": "other"}, {"specimen_id": "different"}, {"program_id": "different"},
    {"payload_sha256": "0" * 64}, {"worker_execution_id": "wrong"},
    {"dispatch_replayed": True}, {"dispatch_request": {}}, {"request_id": "unseen"},
])
def test_conflicting_acknowledgement_does_not_reuse_valid_event(dispatch_receipt, updates):
    result, _ = dispatch_receipt
    proof = _windows_utm_evidence_audit_from_raw_result({**result, **updates}, run_id="run-1")
    assert proof["request_audit_log"]["execute_identity_match"] is False


def test_worker_specific_ids_are_matched_even_with_local_claim(dispatch_receipt):
    result, row = dispatch_receipt
    row.update(request_id="worker-1", execution_id="worker-2")
    result.update(request_id="worker-1", worker_execution_id="worker-2")
    proof = _windows_utm_evidence_audit_from_raw_result(result, run_id="run-1")["request_audit_log"]
    assert proof["ok"]
    assert proof["execute_identity_detail"]["expected"]["execution_id"] == "worker-2"
    assert proof["execute_identity_detail"]["expected"]["request_id"] == "worker-1"


@pytest.mark.parametrize("missing", ["run_id", "sequence_id", "program_id", "specimen_id"])
def test_a_local_receipt_cannot_replace_missing_agent_context(dispatch_receipt, missing):
    from utils.utm_audit import IDENTITY, match_execution, worker_expectation
    result, row = dispatch_receipt
    expected = {k: row[k] for k in IDENTITY}
    expected[missing] = ""
    assert match_execution([row], worker_expectation(result, expected)) is None


@pytest.mark.parametrize("invalid", ["1", "x" * 64, 42, {"invalid": True}])
def test_malformed_dispatch_digest_never_proves_execution(dispatch_receipt, invalid):
    result, row = dispatch_receipt
    result["dispatch_request"]["payload_sha256"] = row["payload_sha256"] = invalid
    audit = _windows_utm_evidence_audit_from_raw_result(result, run_id="run-1")
    assert not audit["request_audit_log"]["ok"]


@pytest.fixture
def validation_report(dispatch_receipt):
    from utils.utm_audit import IDENTITY
    result, row = dispatch_receipt
    return {
        **{key: row[key] for key in IDENTITY},
        "execute_sent": True,
        "request_audit_log": result["request_audit_log"],
        "evidence": {"execution": result},
    }


def test_worker_identity_survives_promotion_and_revalidation(validation_report):
    from app import main
    promotion = main._windows_utm_runtime_metadata_from_live_validation_report(validation_report, run_id="run-1")
    assert not promotion["verified"]  # No real files or physical test.
    proof = promotion["evidence_audit"]["request_audit_log"]
    assert proof["ok"]
    rechecked = main._windows_utm_evidence_audit_from_metadata(promotion, run_id="run-1")
    assert rechecked["request_audit_log"]["ok"]
    assert rechecked["request_audit_log"]["execute_identity_detail"] == proof["execute_identity_detail"]
    assert not rechecked["proof_ready"]


def test_selected_run_cannot_borrow_a_different_run_report(validation_report):
    from app import main
    meta = {"last_windows_utm_physical_validation": validation_report}
    audit = main._windows_utm_evidence_audit_from_metadata(meta, run_id="new-run")
    assert not audit["request_audit_log"]["ok"]
    promotion = main._windows_utm_runtime_metadata_from_live_validation_report(validation_report, run_id="run-1")
    audit = main._windows_utm_evidence_audit_from_metadata(promotion, run_id="new-run")
    assert not audit["request_audit_log"]["ok"]


@pytest.mark.parametrize("field,wrong", [
    ("execution_id", "wrong"), ("run_id", "wrong-run"),
    ("sequence_id", "another"), ("specimen_id", "wrong-sample"),
    ("program_id", "different"), ("payload_sha256", "f" * 64),
])
def test_changed_prior_expectation_fails_revalidation(validation_report, field, wrong):
    from app import main
    promotion = main._windows_utm_runtime_metadata_from_live_validation_report(validation_report, run_id="run-1")
    report = promotion["equipment_report"]["live_evidence_audit"]["request_audit_log"]
    report["execute_identity_detail"]["expected"][field] = wrong
    audit = main._windows_utm_evidence_audit_from_metadata(promotion, run_id="run-1")
    assert not audit["request_audit_log"]["ok"]


def test_conflicting_worker_acknowledgment_fails_revalidation(validation_report):
    from app import main
    promotion = main._windows_utm_runtime_metadata_from_live_validation_report(validation_report, run_id="run-1")
    promotion["equipment_result"]["worker_execution_id"] = "another-worker"
    audit = main._windows_utm_evidence_audit_from_metadata(promotion, run_id="run-1")
    assert not audit["request_audit_log"]["ok"]


@pytest.mark.parametrize("case", [
    "omitted", "missing_run", "missing_specimen", "different", "matched",
    "changed_specimen", "changed_run", "became_current", "default_specimen", "changed_during_save",
])
def test_manual_validation_is_bound_at_both_ends(tmp_path, monkeypatch, case):
    """Even a verified worker response cannot name an unrelated current specimen."""
    import json
    from dataclasses import replace
    from pathlib import Path
    from types import SimpleNamespace
    from fastapi.testclient import TestClient
    from app import main
    from app.routes import utm_preflight

    paths = replace(main.RUNTIME_PATHS, memory_root=tmp_path / "memory", artifact_root=tmp_path / "artifacts")
    monkeypatch.setattr(main, "RUNTIME_PATHS", paths)
    state = main.controller._state.model_copy(deep=True)
    monkeypatch.setattr(main.controller, "_state", state)
    state.run_id = "current-run"
    specimen = "specimen-live-validation" if case == "default_specimen" else "sample-1"
    state.current_experiment_spec = {"specimen_id": specimen}
    prior = {key: {"previous": specimen} for key in (
        "equipment_result", "equipment_report", "utm_data_ready", "equipment_handoff",
        "last_windows_utm_physical_validation", "last_windows_utm_live_validation",
        "last_windows_utm_runtime_promotion")}
    state.run_metadata = dict(prior)
    original = paths.artifact_root / "equipment/current-run/live_validation/lab_equipment_utm_live_validation.json"
    original.parent.mkdir(parents=True)
    original.write_text("original evidence")

    bridge = SimpleNamespace(health=lambda _: {"ok": True}, list_programs=lambda _: {"ok": True})
    monkeypatch.setattr(main, "_equipment_bridge", lambda: bridge)
    monkeypatch.setattr(utm_preflight, "_windows_bridge_request_log_from_bridge", lambda *a, **kw: {})
    for check in ("_windows_utm_readiness_from_bridge", "_windows_utm_live_preflight_from_bridge"):
        monkeypatch.setattr(utm_preflight, check, lambda *a, **kw: {"ready_for_autonomous_profile": True})
    dispatched = []
    def execute(bridge, payload):
        dispatched.append(payload)
        if case == "changed_run":
            state.run_id = "next-run"
        if case in {"changed_specimen", "became_current"}:
            state.current_experiment_spec["specimen_id"] = "sample-2"
        return {"ok": True}
    monkeypatch.setattr(main, "_manual_windows_run", execute)
    if case == "changed_during_save":
        persist = main._persist_windows_utm_live_validation
        def save(report):
            if report.get("runtime_promotion"):
                state.current_experiment_spec["specimen_id"] = "sample-2"
            return persist(report)
        monkeypatch.setattr(main, "_persist_windows_utm_live_validation", save)
    def promote(report, *, run_id):
        return {"verified": True, **{key: {"sample": report["specimen_id"]}
                for key in ("equipment_result", "equipment_report", "utm_data_ready", "equipment_handoff")}}
    monkeypatch.setattr(main, "_windows_utm_runtime_metadata_from_live_validation_report", promote)
    async def emit(**kw):
        assert case == "matched", "A manual report must not be registered as a current experiment result"
    monkeypatch.setattr(main.controller, "emit_workspace_result", emit)
    client = TestClient(main.app)
    body = {"confirm_live_execute": True, "confirm_physical_setup_safe": True}
    if case not in ("omitted", "missing_run"):
        body["run_id"] = state.run_id
    if case not in ("omitted", "missing_specimen", "default_specimen"):
        body["specimen_id"] = "sample-2" if case in {"different", "became_current"} else specimen
    response = client.post("/api/equipment/windows/live-validation", json=body)
    assert response.status_code == 200
    report = response.json()
    assert len(dispatched) == 1
    assert original.read_text() == "original evidence"
    artifact = report["report_artifact"]
    path = Path(artifact["path"])
    assert path.is_relative_to(paths.artifact_root)
    stored = json.loads(path.read_text())
    assert stored["runtime_promotion"] == report["runtime_promotion"]
    assert client.get(artifact["url"]).json() == stored
    if case == "matched":
        assert report["runtime_promotion"]["evidence_scope"] == "experiment"
        assert state.run_metadata["equipment_handoff"] == {"sample": specimen}
    else:
        assert report["runtime_promotion"]["evidence_scope"] == "standalone"
        assert all(state.run_metadata[key] == value for key, value in prior.items())
        if case in {"changed_run", "changed_specimen", "became_current", "changed_during_save"}:
            assert "last_windows_utm_standalone" not in state.run_metadata
            assert not report["runtime_promotion"]["evidence_id"]
        else:
            separate = state.run_metadata["last_windows_utm_standalone"]
            assert separate["run_id"] != state.run_id
            assert report["runtime_promotion"]["evidence_id"] == separate["run_id"]
            audit = client.get("/api/equipment/windows/evidence-audit", params={"run_id": separate["run_id"]})
            assert audit.status_code == 200 and audit.json()["run_id"] == report["run_id"]
            assert separate["metadata"]["equipment_result"]["sample"] == report["specimen_id"]
        if case == "omitted":
            assert dispatched[0]["run_id"] != state.run_id
            again = client.post("/api/equipment/windows/live-validation", json=body).json()
            assert dispatched[1] == dispatched[0]
            assert again["report_artifact"]["path"] != artifact["path"]
            assert client.get(artifact["url"]).json() == stored
            first_id = report["runtime_promotion"]["evidence_id"]
            second_id = again["runtime_promotion"]["evidence_id"]
            # Keep the worker retry identity, but never let the first tab
            # review a later manual measurement as its own.
            for route in ("evidence-audit", "proof-package"):
                stale = client.get(f"/api/equipment/windows/{route}", params={"run_id": first_id})
                assert stale.status_code == 404
            assert first_id == report["validation_id"] != second_id == again["validation_id"]
            latest = client.get("/api/equipment/windows/evidence-audit", params={"run_id": second_id})
            assert latest.status_code == 200 and latest.json()["run_id"] == again["run_id"]
