import time
from types import SimpleNamespace as NS

import pytest

from agents.analysis.agent import AnalysisAgent
from orchestrator.state import Mode, OrchestratorState


def physical():
    state = OrchestratorState(mode=Mode.LIVE, run_id="run", experiment_id="exp", loop_count=1)
    binding = dict(profile_id="p", session_id="s", revision=5)
    task = dict(task_id="printer-scale-utm-left", revision=12, target="physical", mode="planning")
    state.current_experiment_spec = dict(specimen_id="A", specimen_size_mm=[50]*3, mtc_task=task, cas_scale=binding)
    research = dict(run_id="run", experiment_id="exp", loop_id="loop-1", specimen_id="A", target="physical", print_job_id="print")
    now = time.time()
    rows = [dict(sequence=i, kind="measurement", received_at=now - (7-i)*.02,
                 values={"weight":2. if i<=3 else 14.5}, units={"weight":"g"}, valid=True)
            for i in range(1,7)]
    scale = dict(scale_profile_id="p", scale_session_id="s", scale_revision=5,
                 job_id="job", weight_sequences=[4,5,6], weight_g=14.5, measurement_state="measured",
                 measurement_at=now, node_id="weigh")
    run = dict(robot_run_id="robot", status="SUCCEEDED", plan_only=False, mode="planning", revision=12,
               task_id=task["task_id"], research=research, measurements={"job":scale},
               node_states={"weigh":"SUCCESS"}, utm_placement={"node_id":"weigh","robot_run_id":"robot"})
    state.run_metadata.update(specimen_result=dict(specimen_id="A", print_job_id="print", slicer_mass_g=20),
                              mtc_execution=dict(robot_run_id="robot", receipt=run))
    return state, rows, scale


def test_measured_transfer_replaces_slicer_for_analysis(tmp_path):
    from experiments import transfer_mass as tm
    state, rows, _ = physical()
    tm.seal(state, tmp_path, rows[:3], rows[3:])
    from app.workcell_display import project
    from utils.utm_clear_cycle import scope
    state.run_metadata["utm_verifications"] = dict(scope(state), verification_1={"confirmed": True})
    assert project(state)["verified"] is True
    assert project(state)["mass_g"] == 12.5
    assert "session_id" not in str(project(state))
    state.loop_count += 1
    assert project(state).get("mass_g") is None
    assert not project(state).get("verified")
    state.loop_count -= 1
    assert tm.require(state, tmp_path)["mass_g"] == pytest.approx(12.5)
    agent = AnalysisAgent()
    geometry = agent._specimen_geometry(state)
    assert geometry["mass_g"] == 12.5
    curve = [dict(displacement_mm=i, force_N=i*80., time_s=i) for i in range(26)]
    assert agent._metrics(curve, geometry)["specific_energy_absorption_J_per_g"] == pytest.approx(2.)
    state.loop_count += 1
    with pytest.raises(ValueError):
        tm.require(state, tmp_path)


@pytest.mark.parametrize("fault", ["session","job","ambiguous","missing","simulated","unstable","zero","stale","reused","sequence"])
def test_invalid_mass_never_falls_back(tmp_path, fault):
    from experiments import transfer_mass as tm
    state, rows, sample = physical()
    run = state.run_metadata["mtc_execution"]["receipt"]
    if fault == "session": sample["scale_session_id"]="unknown"
    if fault == "job": run["research"]["print_job_id"]="old"
    if fault == "ambiguous": run["measurements"]["extra"]=sample
    if fault == "missing": sample["measurement_state"]="unavailable"
    if fault == "simulated": run["plan_only"]=True
    if fault == "unstable": rows[-1]["values"]["weight"]=16.
    if fault == "zero":
        for r in rows: r["values"]["weight"]=14.5
    if fault == "stale": rows[0]["received_at"] -= 500
    if fault == "sequence": rows[5]["sequence"]=20
    if fault == "reused":
        tm.seal(state, tmp_path, rows[:3], rows[3:])
        state.current_experiment_spec["specimen_id"]=run["research"]["specimen_id"]="B"
        state.run_metadata["specimen_result"]["specimen_id"]="B"
    with pytest.raises(ValueError):
        tm.seal(state, tmp_path, rows[:3], rows[3:])
    assert AnalysisAgent()._specimen_geometry(state)["mass_g"] == 0


def test_missing_receipt_blocks_press_before_workcell_call(tmp_path):
    from orchestrator.step_receipt import StepReceipt
    from experiments.workcell import Busy
    state, _, _ = physical()
    with pytest.raises(Busy, match="CAS"):
        StepReceipt(state, "equipment", NS(memory_root=tmp_path), tmp_path).start()
