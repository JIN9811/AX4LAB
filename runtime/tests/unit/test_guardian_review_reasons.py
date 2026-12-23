"""A blocked owner review and missing operator input have distinct remedies."""
import pytest

from app.control.incidents import IncidentHandling
from orchestrator.state import Mode, OrchestratorState, Stage
from policies.guardian_gate import gate_blocks_execution, guardian_gate
from policies.guardian_risk import _map_reason_code


@pytest.mark.parametrize("stage,code", [
    (Stage.EQUIPMENT, "EQUIPMENT_WORKFLOW_REVIEW_REQUIRED"),
    (Stage.EQUIPMENT, "EQUIPMENT_REVIEW_REQUIRED"),
    (Stage.VISION, "VISION_REVIEW_REQUIRED"),
    (Stage.MANIPULATION, "MANIPULATION_REVIEW_REQUIRED"),
    (Stage.MANIPULATION, "MTC_STATUS_REVIEW_REQUIRED"),
    (Stage.MANIPULATION, "BED_PICKUP_REVIEW_REQUIRED"),
    (Stage.MANIPULATION, "RS_PICKUP_REVIEW_REQUIRED"),
])
def test_known_owner_review_is_still_blocking_without_fabricating_missing_input(stage, code):
    state = OrchestratorState(run_id="r", experiment_id="e", stage=stage, mode=Mode.LIVE)
    gate = guardian_gate(state=state, stage=stage.value, phase="post",
                         payload={"failure_code": code, "blocking_reasons": [code]})
    assert gate_blocks_execution(gate)
    assert any(alarm["severity"] == "blocking" and alarm["reason_code"] == code for alarm in gate["alarms"])
    assert all(alarm["reason_code"] != "MISSING_REQUIRED_INPUT" for alarm in gate["alarms"])
    assert IncidentHandling._guardian_reason_code(stage.value, "component", code, "blocked") == code
    hint = IncidentHandling._hardware_alert_recovery_hint(stage.value, "component", code)
    assert "review" in hint.lower() and "preflight" not in hint


def test_review_with_independent_missing_input_reports_both_and_preserves_stop():
    state = OrchestratorState(run_id="r", experiment_id="e", stage=Stage.EQUIPMENT, mode=Mode.LIVE)
    code = "EQUIPMENT_WORKFLOW_REVIEW_REQUIRED"
    gate = guardian_gate(state=state, stage="equipment", phase="post", payload={
        "failure_code": code, "requires_operator_input": True, "safe_stop_recommended": True,
        "execution": {"failure_code": "ARTIFACT_MISSING"},
    })
    assert gate_blocks_execution(gate)
    assert {code, "MISSING_REQUIRED_INPUT", "SYSTEM_SAFE_STOP_RECOMMENDED", "ARTIFACT_MISSING"} <= {
        alarm["reason_code"] for alarm in gate["alarms"]}
    assert _map_reason_code("REQUIRED_PROGRAM_ID") == "MISSING_REQUIRED_INPUT"
    assert _map_reason_code("HUMAN_APPROVAL_REQUIRED") == "HUMAN_APPROVAL_REQUIRED"
