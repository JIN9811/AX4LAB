"""Dashboard aggregates should follow the same resolved gate evidence as the runtime."""
from types import SimpleNamespace

import pytest

from app.planning_display import PlanningDisplay
from app.routes.guardian_status import bind_guardian_status


def _report(gates, compact=False):
    services = SimpleNamespace(_approval_events_for_run=lambda rid: {})
    meta = {"guardian_gates": gates}
    if compact:
        meta = PlanningDisplay._compact_planning_run_metadata(meta)
    return bind_guardian_status(services)(snapshot={"state": {"run_id": "run", "run_metadata": meta}})


def _block():
    return {"gate_id": "failed-1", "stage": "equipment", "decision": "block",
            "reason_code": "OLD", "risk_vector": {"hardware": .78},
            "audit_log": {"lifecycle": "resolved", "resolved_by": "confirmed-recheck"}}


@pytest.mark.parametrize("compact", [False, True])
def test_resolved_action_stays_in_history_only(compact):
    report = _report([_block(), {"gate_id": "now", "decision": "allow"}], compact)
    assert report["status"] == "allow"
    assert report["gate_timeline"][0]["decision"] == "block"
    assert report["gate_timeline"][0]["resolved_by"] == "confirmed-recheck"
    assert report["blocked_actions"]["gates"] == []
    assert report["summary"]["risk_score"] == 0


@pytest.mark.parametrize("compact", [False, True])
@pytest.mark.parametrize("decision", ["block", "safe_stop"])
def test_open_holds_outlive_display_limits(compact, decision):
    item = _block()
    item["decision"] = decision
    del item["audit_log"]["resolved_by"]
    report = _report([item] + [{"decision": "allow"} for _ in range(90)], compact)
    assert report["status"] == ("blocked" if decision == "block" else "safe_stop")
    assert report["blocked_actions"]["gates"][0]["gate_id"] == "failed-1"
    assert report["summary"]["risk_score"] == .78
