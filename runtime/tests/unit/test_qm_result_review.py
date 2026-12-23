"""QM prompt projection and the one-use result-only authority."""
from copy import deepcopy
from types import SimpleNamespace

import pytest
from agents.equipment.decision import _prompt_context, _qm_terminal_sources
from agents.equipment.qm_result_review import active, admitted, restrict_tool
from app.routes.run_recovery import ResultReviewApproval


def evidence():
    return dict(phase="terminal_review", success=True,
                experiment_spec=dict(qm100t_trial=dict(test_no="test", parameters={"z_mm": 50}),
                                     geometry_result=dict(ok=True, stl_path="/model", quality="pass"),
                                     geometry_preview=dict(ok=True, stl_path="/model", quality="pass")),
                execution=dict(equipment_result=dict(status="verified_complete", measured_load=200),
                               raw_data_export=dict(sha256="digest", path="/original.csv"),
                               hardware_alerts=[dict(message="fault", source_path="sensor")]),
                diagnostics=[{"screenshot": {"sha256": "frame"}}])


def test_compact_projection_preserves_evidence_and_original():
    doc = evidence()
    frozen = deepcopy(doc)
    projected = _prompt_context(doc, native=True)
    assert doc == frozen
    assert projected["execution"] == doc["execution"]
    assert projected["diagnostics"] == doc["diagnostics"]
    assert projected["experiment_spec"]["qm100t_trial"] == doc["experiment_spec"]["qm100t_trial"]
    assert "geometry_preview" not in projected["experiment_spec"]
    assert projected["experiment_spec"]["geometry_result"]["quality"] == "pass"


@pytest.mark.parametrize("key", ["phase", "success", "status", "trial"])
def test_exclude_unverified_or_non_qm_context(key):
    doc = evidence()
    if key == "phase":
        doc[key] = "select"
    elif key == "success":
        doc[key] = False
    elif key == "status":
        doc["execution"]["equipment_result"]["status"] = "failed"
    else:
        doc["experiment_spec"].pop("qm100t_trial")
    before = deepcopy(doc)
    _qm_terminal_sources(doc)
    assert doc == before


def test_read_only_permission_cannot_be_recreated_from_metadata():
    trial = {"test_no": "id"}
    proof = dict(run_id="r", loop_id=2, specimen_id="sample", worker="bridge", workflow="original",
                 attempt_id="audit", restart={"kind": "qm_collection_only"}, clear={"state": "error"}, trial=trial)
    state = SimpleNamespace(run_id="r", loop_count=2, is_paused=False, stop_requested=False,
        safe_stop_requested=False, emergency_stop_requested=False,
        current_experiment_spec={"qm100t_trial": trial, "specimen_id": "sample"},
        run_metadata=dict(equipment_explicit_restart=deepcopy(proof["restart"]), utm_clear_execution={"state": "error"},
                          qm_result_review=dict(status="submitted", workflow="original", attempt_id="audit")))
    payload = dict(workflow_execution_id="original", run_id="r", specimen_id="sample", bridge_id="bridge")
    assert active(state) is None
    with admitted(state, proof):
        assert active(state) == proof
        restrict_tool(state, "equipment.pyautogui.screenshot", payload)
        for tool in ("equipment.pyautogui.run", "equipment.pyautogui.collect_qm_raw_csv", "robot.move"):
            with pytest.raises(ValueError):
                restrict_tool(state, tool, payload)
        with pytest.raises(ValueError):
            restrict_tool(state, "equipment.pyautogui.screenshot", dict(payload, bridge_id="other"))
        with pytest.raises(ValueError):
            active(deepcopy(state))
        state.run_metadata["utm_clear_execution"]["state"] = "requested"
        with pytest.raises(ValueError):
            active(state)
    assert active(state) is None


def test_approval_forbids_extra_actions_and_coercion():
    valid = dict(test_no="id", specimen_id="sample", source_execution_id="equipment-"+"a"*32,
                 flow_digest="b"*64, csv_sha256="c"*64, confirm_review_only=True)
    assert ResultReviewApproval(**valid).confirm_review_only
    for change in ({"confirm_review_only": "true"}, {"confirm_compression_only": True}, {"csv_sha256": "bad"}):
        with pytest.raises(ValueError):
            ResultReviewApproval(**{**valid, **change})
