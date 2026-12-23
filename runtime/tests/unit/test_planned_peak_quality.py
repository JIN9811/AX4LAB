"""Only verified fixed-travel tests can explain a peak at the last sample."""
import pytest

from agents.analysis.agent import AnalysisAgent
from orchestrator.state import Mode, OrchestratorState, Stage


def _state():
    return OrchestratorState(
        run_id="run", experiment_id="experiment", mode=Mode.TEST, stage=Stage.ANALYSIS,
        current_experiment_spec={
            "specimen_id": "sample", "specimen_size_mm": [50., 50., 50.],
            "equipment_profile_id": "qm",
            "qm100t_trial": {
                "profile_id": "qm", "confirmed": True, "test_no": "E-123",
                "parameters": {"x_mm": 50., "y_mm": 50., "z_mm": 50.,
                               "end_displacement_mm": 35., "speed_mm_min": 50., "load_range_kgf": 2000},
            },
        },
        run_metadata={"equipment_result": {
            "ok": True, "status": "verified_complete", "run_id": "run", "loop_id": 0,
            "specimen_id": "sample", "identity": {"test_no": "E-123", "sample_no": "0"},
        }},
    )


def _curve(end=35, direction=1):
    return [{"displacement_mm": 7.0 + direction * x,
             "force_N": 1200. if x == end else 970. if x == 3 else 10. * x}
            for x in range(end + 1)]


def _review(state, curve):
    agent = AnalysisAgent()
    metrics = agent._metrics(curve, agent._specimen_geometry(state))
    quality = agent._quality_gate(agent._curve_signal_quality(curve), metrics, {}, True)
    tags = agent._failure_tags({}, metrics, state.run_metadata["equipment_result"])
    return metrics, quality, tags


@pytest.mark.parametrize("direction", [1, -1])
def test_end_peak_at_verified_travel_keeps_raw_maximum_and_full_quality(direction):
    metrics, gate, tags = _review(_state(), _curve(direction=direction))
    assert gate["warnings"] == tags == []
    assert gate["score"] == 1.0 and gate["ok_for_bo"]
    quality = metrics["curve_quality"]
    assert quality["ok"] and quality["peak_at_planned_end"]
    assert quality["planned_end_displacement_mm"] == quality["measured_end_travel_mm"] == 35.
    assert metrics["peak_force_N"] == 970.
    assert metrics["displacement_at_peak_mm"] == 3.
    assert metrics["full_curve_peak_force_N"] == 1200.


@pytest.mark.parametrize("end", [24, 25, 34, 36])
def test_unexpected_ending_keeps_warning_even_if_scoring_window_complete(end):
    _, gate, tags = _review(_state(), _curve(end))
    assert "peak_at_curve_boundary" in tags
    assert gate["score"] < 1.
    assert gate["ok_for_bo"] == (end >= 25)


@pytest.mark.parametrize("change", ["missing", "unconfirmed", "profile", "test", "run", "specimen",
                                     "loop", "incomplete", "invalid", "synthetic"])
def test_unverified_plan_cannot_explain_boundary_peak(change):
    state = _state()
    spec = state.current_experiment_spec
    trial = spec["qm100t_trial"]
    result = state.run_metadata["equipment_result"]
    if change == "missing":
        del spec["qm100t_trial"]
    elif change == "unconfirmed":
        trial["confirmed"] = False
    elif change == "profile":
        trial["profile_id"] = "another"
    elif change == "test":
        result["identity"]["test_no"] = "other"
    elif change in {"run", "specimen", "loop"}:
        result[change + "_id"] = "other"
    elif change == "incomplete":
        result["status"] = "failed"
    elif change == "invalid":
        trial["parameters"]["end_displacement_mm"] = "35"
    else:
        result["synthetic"] = True
    _, gate, tags = _review(state, _curve())
    assert "peak_at_curve_boundary" in gate["warnings"]
    assert "peak_at_curve_boundary" in tags


def test_planned_end_does_not_suppress_first_sample_or_other_defects():
    curve = _curve()
    curve[0]["force_N"] = 1500.
    _, gate, tags = _review(_state(), curve)
    assert "peak_at_curve_boundary" in tags
    assert "no_positive_force" in gate["warnings"]
    _, gate, tags = _review(_state(), _curve()[::5])
    assert "low_point_count" in tags
    state = _state()
    state.current_experiment_spec["qm100t_trial"]["parameters"]["end_displacement_mm"] = 24.
    _, gate, tags = _review(state, _curve(24))
    assert "insufficient_displacement_for_50pct_energy" in tags
    assert "peak_at_curve_boundary" in tags
    assert not gate["ok_for_bo"]


def test_live_trial_requires_the_reviewed_identity_and_flow():
    from agents.equipment.qm100t_cycle import planned_trial
    from utils.compute_jobs import execute
    state = _state()
    state.mode = Mode.LIVE
    spec = state.current_experiment_spec
    trial = spec["qm100t_trial"]
    trial["flow_digest"] = "1" * 64
    spec["qm100t_trial"] = planned_trial(state, spec, trial)
    result = state.run_metadata["equipment_result"]
    result["identity"]["test_no"] = spec["qm100t_trial"]["test_no"]
    geometry = AnalysisAgent()._specimen_geometry(state)
    job = execute("analysis.metrics", {"geometry": geometry, "curve": _curve()})
    assert job["metrics"]["curve_quality"]["peak_at_planned_end"] is True
    state.experiment_id = "other"
    assert "peak_at_curve_boundary" in _review(state, _curve())[2]
    state.experiment_id = "experiment"
    del spec["qm100t_trial"]["flow_digest"]
    assert "peak_at_curve_boundary" in _review(state, _curve())[2]
