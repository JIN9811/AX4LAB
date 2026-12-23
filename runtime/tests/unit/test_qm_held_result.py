"""No second physical command to recover a completed trial's response format."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from agents.equipment.qm_result_review import admitted
from app import qm_result_review as rr
from experiments.workcell import Busy
from orchestrator.step_receipt import _recheck_session


def review():
    trial = {"test_no": "T"}
    proof = dict(run_id="r", loop_id=2, specimen_id="s", trial=trial, workflow="owned",
                 attempt_id="a", restart=None, clear={"state": "error"})
    decision = dict(phase="terminal_review", status="review_required", request=None, scope_valid=True,
                    error="ValueError: decision could not be validated", llm_used=True,
                    failure_code="EQUIPMENT_REVIEW_REQUIRED", response_attempts=[dict(
                        status="parsed", finish_reason="tool_calls", sha256="2"*64)])
    gate = dict(gate_id="g", phase="post", stage="equipment", run_id="r", experiment_id="e", loop_id=2,
                decision="block", agent="equipment_agent", reason_code="EQUIPMENT_WORKFLOW_REVIEW_REQUIRED",
                alarms=[dict(severity="blocking", reason_code="EQUIPMENT_WORKFLOW_REVIEW_REQUIRED",
                             source_path="payload", message="EQUIPMENT_WORKFLOW_REVIEW_REQUIRED"),
                        dict(severity="blocking", reason_code="EQUIPMENT_REVIEW_REQUIRED",
                             source_path="payload.equipment_report.llm_workflow_review.decisions[1]",
                             message=decision["error"])])
    state = SimpleNamespace(run_id="r", loop_count=2, experiment_id="e", is_paused=False, stop_requested=False,
        safe_stop_requested=False, emergency_stop_requested=False,
        current_experiment_spec={"qm100t_trial": trial, "specimen_id": "s"},
        run_metadata=dict(utm_clear_execution=deepcopy(proof["clear"]), equipment_terminal_review_retry="owned",
            qm_result_review=dict(status="submitted", workflow="owned", attempt_id="a"),
            guardian_gates=[gate,dict(gate_id="later", decision="allow")],
            equipment_agent_payload=dict(equipment_decisions=[dict(status="accepted"),decision])))
    return state, proof


def test_recheck_without_explicit_physical_restart_requires_same_owner_permit():
    state, proof = review()
    assert not _recheck_session(state, "equipment", None)
    with admitted(state, proof):
        assert _recheck_session(state, "equipment", None) == "owned"
        assert not _recheck_session(state, "vision", None)
        state.run_metadata["equipment_terminal_review_retry"] = "different"
        with pytest.raises(Busy):
            _recheck_session(state, "equipment", None)
    assert not _recheck_session(state, "equipment", None)


@pytest.mark.parametrize("bad", ["none", "incident", "other_gate", "owner_hold", "no_raw", "rejected",
                                 "stale", "other_alarm", "wrong_trial", "wrong_source", "changed_reason"])
def test_result_gate_is_selected_by_active_evidence_not_position(monkeypatch, bad):
    state, _ = review()
    m = state.run_metadata
    gate = m["guardian_gates"][0]
    decision = m["equipment_agent_payload"]["equipment_decisions"][-1]
    pressure = dict(active_gate_count=1, active_gates=[dict(gate_id="g")], active_incident_count=0)
    monkeypatch.setattr(rr.cr.GuardianAgent, "_resolve_graph_gate_pressure", lambda s: pressure)
    if bad == "incident":
        pressure.update(active_incident_count=1)
    if bad == "other_gate":
        pressure.update(active_gate_count=2)
    if bad == "owner_hold":
        decision.update(request=dict(tool="request_operator"))
    if bad == "no_raw":
        decision.update(response_attempts=[])
    if bad == "rejected":
        decision["response_attempts"][0].update(status="rejected", validation="proposal_mismatch")
    if bad == "stale":
        decision.update(scope_valid=False)
    if bad == "other_alarm":
        gate["alarms"].append(dict(gate["alarms"][0], message="Emergency stop"))
    if bad == "wrong_trial":
        gate.update(loop_id=1)
    if bad == "wrong_source":
        gate["alarms"][1].update(source_path="payload.other")
    if bad == "changed_reason":
        decision.update(error="Other")
    if bad == "none":
        assert rr._result_gate(state) == "g"
    else:
        with pytest.raises(ValueError):
            rr._result_gate(state)


@pytest.mark.parametrize("case", ["exact", "unapproved", "held", "other", "new_csv", "sent", "released", "old"])
def test_readonly_review_replaces_only_unissued_handoff(case):
    from agents.equipment.qm_result_review import admitted
    from orchestrator.state import Stage
    from test_qm_disposal import held
    from utils.utm_clear_cycle import current_clear, merge_utm_clear_cycle, scope

    state, data = held()
    m = state.run_metadata
    state.stage = Stage.EQUIPMENT
    state.is_paused = False
    trial = {"test_no": "T"}
    state.current_experiment_spec["qm100t_trial"] = trial
    proof = dict(**scope(state), trial=trial, workflow="owned", attempt_id="a", restart=None,
                 csv_sha256="f"*64, clear=deepcopy(current_clear(state)))
    m["qm_result_review"] = dict(status="submitted", workflow="owned", attempt_id="a")
    data.update(equipment_workflow_execution_id="other" if case == "other" else "owned",
                equipment_report=dict(llm_workflow_review=dict(accepted=case != "held", execution_id="owned")))
    data["raw_data_export"]["sha256"] = "e"*64 if case == "new_csv" else proof["csv_sha256"]
    if case == "sent":
        m["mtc_clear_execution"] = dict(status="FAILED")
    if case == "released":
        m["fixture_release"] = dict(released=True)
    if case == "old":
        m["equipment_explicit_restart"] = proof["restart"] = dict(kind="qm_collection_only")
    if case == "unapproved":
        merge_utm_clear_cycle(state, Stage.EQUIPMENT, data)
    else:
        with admitted(state, proof):
            merge_utm_clear_cycle(state, Stage.EQUIPMENT, data)
    expected = "requested" if case == "exact" else "error"
    assert current_clear(state)["state"] == expected
    assert current_clear(state)["session_id"] == proof["clear"]["session_id"]
    if case == "exact":
        assert m["qm_result_review"]["prior_clearance"] == proof["clear"]
        assert not m.get("mtc_clear_execution")
        assert m["utm_clear_next_stage"] == "manipulation"


@pytest.mark.parametrize("bad", ["none", "motion", "changed", "safety", "graph", "not_final", "already_claimed"])
async def test_verified_disposal_uses_same_result_owner_only(tmp_path, monkeypatch, bad):
    import asyncio
    from app import qm_disposal, result_continuation as rc
    from test_result_continuation import Controller

    c = Controller(tmp_path)
    c._planning_handoff_task = asyncio.current_task()
    c._state.run_metadata["qm_disposal"] = dict(status="returned", verified=True, session_id="session")
    token = c._state.run_metadata.pop(rc.KEY)
    original_context = c._deps.agent_context
    (tmp_path / "run/recovery").mkdir(parents=True)
    saved = c._state.model_copy(deep=True)
    saved.run_metadata[rc.KEY] = token
    saved_states = []

    async def checkpoint(controller, previous, **kwargs):
        saved_states.append((previous.value, controller._state.stage.value))
        assert not controller._state.is_paused

    monkeypatch.setattr(rc, "after_transition", checkpoint)
    monkeypatch.setattr(qm_disposal, "finished", lambda *a: bad != "motion")
    monkeypatch.setattr(rc, "load", lambda *a: (saved, {}))
    monkeypatch.setattr(rc, "_graph", lambda *a, **kw: "changed" if bad == "graph" else "pinned")
    if bad == "changed":
        c._state.current_experiment_spec["specimen_id"] = "other"
    if bad == "safety":
        c._state.safe_stop_requested = True
    if bad == "not_final":
        c._state.run_metadata["planning_cycle_contract"]["total_cycles"] = 3
    if bad == "already_claimed":
        rc._claim(tmp_path / "run/recovery/results.json", "b"*64).touch()
    if bad == "none":
        await rc.after_disposal(c, "session")
        assert saved_states == [("vision", "analysis")]
        assert len(c.actions) == 1 and c.actions[0]["resume_stage"].value == "analysis"
        assert c._state.stage.value == "complete" and not c._state.is_paused
    else:
        with pytest.raises((ValueError, FileExistsError)):
            await rc.after_disposal(c, "session")
        assert not c.actions and c._state.is_paused
    assert c._deps.agent_context is original_context
