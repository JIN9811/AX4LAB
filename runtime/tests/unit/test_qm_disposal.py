"""Only a missing handoff can be re-evaluated. Recording motion is never enough to release the fixture."""
from copy import deepcopy

import pytest
from app import qm_disposal as disposal
from app.routes.run_recovery import DisposalApproval
from orchestrator.state import Stage, Mode, OrchestratorState
from utils.utm_clear_cycle import scope, merge_utm_clear_cycle, current_clear


def held():
    s = OrchestratorState(run_id="test", experiment_id="exp", stage=Stage.VISION, mode=Mode.LIVE,
                          current_experiment_spec={"specimen_id": "sample"}, is_paused=True)
    s.run_metadata["utm_verifications"] = dict(**scope(s), verification_1=dict(confirmed=True))
    data = dict(equipment_result=dict(**scope(s), status="verified_complete", ok=True),
                utm_data_ready=dict(**scope(s), status="ready"),
                raw_data_export=dict(**scope(s), validated=True), handoff_eligibility=dict(eligible=True),
                next_specimen_readiness=dict(clearance_restored=True, next_test_completed=True))
    merge_utm_clear_cycle(s, Stage.EQUIPMENT, {**data, "handoff_eligibility": {"eligible": False}})
    return s, data


def test_projects_eligible_handoff_without_mutating_live_hold():
    s, data = held()
    before = deepcopy(s)
    projected = disposal._handoff(s, data)
    assert s == before
    assert current_clear(projected)["state"] == "requested"
    assert current_clear(projected)["session_id"] == current_clear(s)["session_id"]
    assert projected.is_paused and current_clear(s)["state"] == "error"


@pytest.mark.parametrize("fault", ["executed", "attempt", "denied", "unknown", "changed", "unverified", "released"])
def test_fail_closed_on_ambiguous_before_dispatch(fault):
    s, data = held()
    m = s.run_metadata
    if fault == "executed":
        m["mtc_clear_execution"] = {"status": "FAILED"}
    elif fault == "attempt":
        m["manipulation_skill_attempts"] = {"key": {"task_id": "clear_utm_to_disposal"}}
    elif fault == "denied":
        current_clear(s)["failure_code"] = "MANIPULATION_REVIEW_REQUIRED"
    elif fault == "unknown":
        current_clear(s)["executor"] = "saved_mtc"
    elif fault == "changed":
        data["equipment_result"]["specimen_id"] = "stale"
    elif fault == "released":
        m["fixture_release"] = {"released": True}
    else:
        data["raw_data_export"]["validated"] = False
    with pytest.raises(ValueError):
        disposal._handoff(s, data)
    assert current_clear(s)["state"] == "error"


def test_confirmation_is_strict_and_bound_to_the_task():
    fields = dict(arms_and_path_clear=True, platen_and_bin_ready=True, confirm_disposal=True,
                  robot_run_id="0"*32, specimen_id="sample", session_id="session", test_no="test",
                  task_id="utm-pick-auto", revision=1, csv_sha256="a"*64, task_sha256="b"*64)
    proof = dict(fields, task={"task_id": "utm-pick-auto", "revision": 1}, transfer_id=fields["robot_run_id"])
    disposal._approve(DisposalApproval(**fields), proof)
    for key, changed in (("revision", 2), ("arms_and_path_clear", False), ("task_sha256", "e"*64),
                         ("confirm_disposal", "true"), ("platen_and_bin_ready", False), ("test_no", "wrong")):
        with pytest.raises(ValueError):
            disposal._approve(DisposalApproval(**{**fields, key: changed}), proof)


def test_never_reports_success_from_motion_alone():
    state, data = held()
    projected = disposal._handoff(state, data)
    clear = current_clear(projected)
    projected.stage = Stage.ANALYSIS
    clear.update(state="done", success=True, executor="saved_mtc")
    assert not disposal.finished(projected, clear["session_id"])


def unissued():
    s, data = held()
    s.run_metadata.pop("utm_clear_execution")
    merge_utm_clear_cycle(s, Stage.EQUIPMENT, data)
    s.stage = Stage.ERROR
    s.run_metadata["workcell"] = dict(**scope(s), status="held", stage="manipulation",
        operation="manipulation", reason="RS_CLEARANCE_TASK_REQUIRED", mode="live")
    return s, data


def test_expired_workcell_review_preserves_the_original_unissued_removal():
    s, data = unissued()
    before = deepcopy(s)
    restored = disposal._handoff(s, data)
    assert s == before
    assert restored.stage == Stage.MANIPULATION and restored.is_paused
    assert current_clear(restored) == current_clear(s) and current_clear(s)["state"] == "requested"


@pytest.mark.parametrize("case", ["changed", "dispatched", "released", "attempt", "blocked", "ineligible"])
def test_do_not_reissue_after_possible_removal_or_a_different_hold(case):
    s, data = unissued()
    m = s.run_metadata
    if case == "changed":
        m["workcell"]["specimen_id"] = "different"
    if case == "dispatched":
        m["mtc_clear_execution"] = {"status": "RUNNING"}
    if case == "released":
        m["fixture_release"] = {"released": True}
    if case == "attempt":
        m["manipulation_skill_attempts"] = {"key": {"session_id": current_clear(s)["session_id"]}}
    if case == "blocked":
        m["workcell"]["reason"] = "WORKCELL_OCCUPIED"
    if case == "ineligible":
        data["handoff_eligibility"]["eligible"] = False
    with pytest.raises(ValueError):
        disposal._handoff(s, data)


def test_rebind_requires_current_operator_and_identical_original_execution():
    from experiments import removal
    from app import workcell_review as wc
    s, _ = unissued()
    task = dict(task_id="utm-pick-auto", mode="planning", target="physical", revision=2)
    s.current_experiment_spec.update(removal=task, experiment_devices={"robot": "rebot_b601_rs"},
                                     specimen_size_mm=[50., 50., 50.], removal_review="expired")
    identity = dict(task_id="utm-pick-auto", revision=2, task_sha256="a"*64, xml_sha256="b"*64)
    s.run_metadata["rs_preparation"] = dict(phase="ready", run_id="test",
        removal_review=dict(**scope(s), experiment_id="exp", task=task, identity=identity))
    assert not removal.authorized(s)
    for changed in (None, dict(identity, task_sha256="d"*64), dict(identity, xml_sha256="e"*64),
                    dict(identity, revision=3)):
        with pytest.raises(ValueError):
            wc.renew_removal(s, changed, confirmed=True)
    with pytest.raises(ValueError):
        wc.renew_removal(s, identity, confirmed=False)
    renewed = wc.renew_removal(s, identity, confirmed=True)
    assert not removal.authorized(s)
    assert removal.authorized(renewed)
    assert renewed.current_experiment_spec == dict(s.current_experiment_spec,
        removal_review=renewed.current_experiment_spec["removal_review"])
