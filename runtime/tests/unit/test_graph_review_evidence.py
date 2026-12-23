"""A graph review is separate from measurement accuracy and device availability."""
from copy import deepcopy

import pytest

from agents.core.guardian.agent import GuardianAgent
from app.bootstrap import load_runtime
from orchestrator.approval_binding import fingerprint
from orchestrator.state import Mode, Stage
from policies.guardian_gate import guardian_gate

LEGACY = "live dry-run evidence is not attached to runtime_graph metadata"
CODE = "GRAPH_REVIEW_UNVERIFIED"


def controller():
    c = load_runtime()
    c._state.mode = Mode.LIVE
    c._state.stage = Stage.DESIGN
    return c


def graph_record(c):
    from graphs.review_catalog import module_snapshot
    graph = c._active_graph_config()
    modules = module_snapshot(c._active_graph_module_root() / "modules", graph)
    return dict(graph_id=graph.id, digest=fingerprint(graph.model_dump(mode="json")),
                module_snapshot_hash=fingerprint(modules), live_gate_recorded=True,
                dry_run_at="2026-12-19T01:00:00+00:00", step_count=7)


def pre_gate(c):
    loop = c._new_execution_run_loop(interval_seconds=0, on_event=None)
    payload = loop._pre_run_gate_payload()
    return guardian_gate(state=c._state, stage="runtime", phase="pre_run", payload=payload), payload


@pytest.mark.parametrize("mismatch", ["none", "absent", "stale", "module", "graph", "draft", "digest_only"])
def test_only_the_reviewed_program_satisfies_graph_evidence(mismatch):
    c = controller()
    record = graph_record(c)
    if mismatch == "module":
        record["module_snapshot_hash"] = "c" * 64
    if mismatch == "graph":
        record["digest"] = "e" * 64
    if mismatch == "draft":
        record["live_gate_recorded"] = False
    if mismatch != "absent":
        c._state.run_metadata["runtime_graph"] = {"graph_hash": record["digest"]}
    c._graph_review_lookup = lambda graph: (mismatch not in ("absent", "stale", "digest_only"),
                                             {} if mismatch in ("absent", "digest_only") else record)
    gate, payload = pre_gate(c)
    if mismatch == "none":
        assert gate["decision"] == "allow"
        assert payload["graph"]["review"]["dry_run_at"] == record["dry_run_at"]
        # Editing the draft after admission cannot replace this run's evidence.
        record["dry_run_at"] = "changed"
        c._graph_review_lookup = lambda graph: (False, {})
        assert pre_gate(c)[1]["graph"]["review"]["dry_run_at"] != "changed"
    else:
        assert gate["decision"] == "allow_with_warning"
        assert gate["reason_code"] == CODE and gate["ok_for_bo"]
        assert gate["risk_vector"]["data"] == gate["risk_vector"]["hardware"] == 0
        assert not payload["graph"].get("review", {}).get("dry_run_at")


def test_historical_warning_projection_is_specific_once_per_run_cycle_and_read_only():
    state = controller()._state
    gates = [guardian_gate(state=state, stage="runtime", phase="pre_run",
                           payload={"warnings": [LEGACY]}) for _ in range(4)]
    for i, item in enumerate(gates):
        item["gate_id"] = str(i)
        item["reason_code"] = item["alarms"][0]["reason_code"] = "DATA_QUALITY_LOW"
    state.run_metadata["guardian_gates"] = gates
    original = deepcopy(gates)
    summary = GuardianAgent._resolve_graph_gate_pressure(state)
    assert original == gates
    assert summary["warning_gate_count"] == 1
    assert summary["primary_reason"] == CODE
    assert summary["warning_gates"][0]["occurrences"] == 4
    post = guardian_gate(state=state, stage="guardian", phase="post",
                         payload={"guardian": {"graph_gate_pressure": summary}})
    assert [v["reason_code"] for v in post["alarms"]] == [CODE]
    assert post["risk_vector"]["hardware"] == 0 and post["risk_vector"]["data"] == 0
    for item in gates[:2]:
        item["loop_id"] = 1
    assert GuardianAgent._resolve_graph_gate_pressure(state)["warning_gate_count"] == 2


def test_same_review_notice_with_an_independent_failure_is_not_coalesced():
    state = controller()._state
    def gate(payload):
        return guardian_gate(state=state, stage="runtime", phase="pre_run", payload=payload)
    notices = [gate({"warnings": [LEGACY]}), gate({"warnings": [LEGACY, "DATA_QUALITY_LOW"]})]
    blocked = gate({"warnings": [LEGACY], "failure_code": "HEARTBEAT_LOST"})
    state.run_metadata["guardian_gates"] = notices + [blocked]
    summary = GuardianAgent._resolve_graph_gate_pressure(state)
    assert summary["status"] == "fail" and summary["active_gate_count"] == 1
    assert summary["warning_gate_count"] == 2
    assert notices[1]["ok_for_bo"] is False and not blocked["ok_for_next_stage"]


@pytest.mark.parametrize("code,expected", [
    ("experiment_metadata_updated", "EXPERIMENT_METADATA_UPDATED"),
    ("METADATA_VERSION_CHANGED", "METADATA_VERSION_CHANGED"),
    ("DATA_QUALITY_LOW", "DATA_QUALITY_LOW"),
    ("DATA_PARSE_FAILED", "DATA_PARSE_FAILED"),
    ("quality check failed", "DATA_QUALITY_LOW"),
    ("invalid sensor data", "DATA_QUALITY_LOW"),
    ("OPERATOR_STOP_REQUESTED", "OPERATOR_STOP_REQUESTED"),
])
def test_reason_classification_is_token_aware(code, expected):
    from policies.guardian_risk import _map_reason_code
    assert _map_reason_code(code) == expected


def test_live_controller_consumes_current_ide_record_and_rejects_changed_sources(monkeypatch):
    from app import main
    from fastapi.testclient import TestClient
    monkeypatch.setattr(main, "_RUNTIME_GRAPH_DRY_RUN_RECORDS", {})
    c = controller()
    c._graph_review_lookup = main.controller._graph_review_lookup
    graph = c._active_graph_config()
    result = TestClient(main.app).post(f"/api/graphs/{graph.id}/dry-run").json()
    record = result["dry_run_record"]
    assert record["live_gate_recorded"] and record["module_snapshot_hash"]
    assert pre_gate(c)[0]["decision"] == "allow"
    first = next(iter(record["module_digests"]))
    prior = main._module_file_digest
    monkeypatch.setattr(main, "_module_file_digest", lambda name: "changed" if name == first else prior(name))
    other = controller()
    other._graph_review_lookup = main.controller._graph_review_lookup
    assert pre_gate(other)[0]["reason_code"] == CODE
    assert pre_gate(c)[0]["decision"] == "allow"


def test_reboot_mixes_historical_and_new_diagnostics_without_counting_the_notice_twice():
    from policies.graph_review import NOTICE
    state = controller()._state
    old, new = [guardian_gate(state=state, stage="runtime", phase="pre_run", payload={"warnings": [message]})
                for message in (LEGACY, dict(reason_code=CODE, message=NOTICE))]
    new["audit_log"]["graph_program_hash"] = "f" * 64
    state.run_metadata["guardian_gates"] = [old, new]
    summary = GuardianAgent._resolve_graph_gate_pressure(state)
    assert summary["warning_gate_count"] == 1
    assert summary["warning_gates"][0]["occurrences"] == 2
    assert summary["warning_gates"][0]["gate_id"] == new["gate_id"]
    assert summary["warning_gates"][0]["program_hashes"] == ["f" * 64]
    assert summary["warning_gates"][0]["unversioned"] == 1
