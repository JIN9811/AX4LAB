"""The next step after a verified QM analysis is Knowledge only."""

import pytest
from app import saved_runs
from app.control.loop_tail import PlanningLoopTail
from orchestrator.state import OrchestratorState, Mode, Stage
from policies.guardian_signals import _collect_alarm_signals


def test_consumed_knowledge_never_falls_back_to_analysis(tmp_path):
    folder = tmp_path / 'run/recovery'
    folder.mkdir(parents=True)
    for name in ('qm_analysis.json', 'qm_analysis.claim', 'qm_knowledge.json'):
        (folder / name).touch(mode=0o600)
    assert saved_runs.selection(tmp_path, 'run') == folder / 'qm_knowledge.json'
    (folder / 'qm_knowledge.claim').touch(mode=0o600)
    with pytest.raises(ValueError):
        saved_runs.selection(tmp_path, 'run')


class Tail(PlanningLoopTail):
    def __init__(self):
        self._state = OrchestratorState(run_id="run", experiment_id="exp", mode=Mode.LIVE,
                                        stage=Stage.KNOWLEDGE)
        self.stages = []

    def _planning_tail_stages(self, stage):
        return {Stage.KNOWLEDGE, Stage.BO}

    def _planning_stage_label(self, stage):
        return stage.value

    def _is_planning_test_spec(self, spec):
        return False

    def _new_execution_run_loop(self, **kw):
        return self

    async def step(self):
        self.stages.append(self._state.stage)
        self._state.stage = Stage.BO


async def test_knowledge_stops_before_bo_and_requires_a_success_receipt():
    c = Tail()
    result = await c._run_planning_loop_tail({}, resume_stage=Stage.KNOWLEDGE, pause_after_knowledge=True)
    assert c.stages == [Stage.KNOWLEDGE]
    assert c._state.is_paused and c._state.stage == Stage.BO
    assert result["decision"] == "knowledge_review_required"


@pytest.mark.parametrize("stage", [Stage.VISION, Stage.EQUIPMENT, Stage.MANIPULATION, Stage.ANALYSIS, Stage.BO])
async def test_knowledge_refuses_to_redispatch_another_stage(stage):
    c = Tail()
    with pytest.raises(ValueError):
        await c._run_planning_loop_tail({}, resume_stage=stage, pause_after_knowledge=True)
    assert not c.stages


def test_curve_warning_summary_emits_the_specific_cause_once():
    summary = {"ok": False, "warnings": ["peak_at_curve_boundary"], "point_count": 100}
    alerts = _collect_alarm_signals({"analysis": {"utm_metrics": {"curve_quality": summary}}})
    assert [a["reason_code"] for a in alerts] == ["PEAK_AT_CURVE_BOUNDARY"]


@pytest.mark.parametrize("detail", [{"warnings": []}, {"warnings": [""]},
                                     {"warnings": ["short"], "severity": "blocking"},
                                     {"warnings": ["short"], "error": "missing channel"}])
def test_unexplained_or_separate_failure_keeps_its_alarm(detail):
    summary = {"ok": False, "point_count": 7, **detail}
    alerts = _collect_alarm_signals({"analysis": {"utm_metrics": {"curve_quality": summary}}})
    assert "RESULT_NOT_OK" in {a["reason_code"] for a in alerts}


def test_unrelated_curve_alarms_do_not_lose_their_failure():
    alerts = _collect_alarm_signals({"equipment": {"curve_quality": {"ok": False, "warnings": ["short"]}}})
    assert "RESULT_NOT_OK" in {a["reason_code"] for a in alerts}


async def test_bo_continuation_stops_before_another_agent():
    c = Tail()
    c._state.stage = Stage.BO

    async def step():
        c.stages.append(c._state.stage)
        c._state.stage = Stage.GUARDIAN

    c.step = step
    await c._run_planning_loop_tail({}, resume_stage=Stage.BO, pause_after_bo=True)
    assert c.stages == [Stage.BO]
    assert c._state.is_paused and c._state.stage == Stage.GUARDIAN


async def test_no_ambiguous_stop_stage():
    c = Tail()
    with pytest.raises(ValueError):
        await c._run_planning_loop_tail({}, resume_stage=Stage.KNOWLEDGE,
                                        pause_after_knowledge=True, pause_after_bo=True)
    assert not c.stages

def _knowledge_peak_packet():
    """A 30 mm virtual sample reaches its 15 mm evaluation window at the last row."""
    tags = ["peak_at_curve_boundary"]
    return {"knowledge": {
        "failure_tags": tags.copy(),
        "knowledge_report": {"experiment_memory": {
            "schema_version": "experiment_knowledge_v1",
            "quality": {"warnings": tags.copy(), "exclusion_reasons": ["failure_tags"], "ok_for_bo": False},
            "metrics": {
                "peak_force_limit_reached": True, "energy_absorption_limit_reached": True,
                "full_curve_displacement_at_peak_mm": 15.0,
                "curve_quality": {
                    "ok": False, "point_count": 80, "monotonic_displacement_ratio": 1.0,
                    "planned_end_displacement_mm": None, "measured_end_travel_mm": 15.0,
                    "peak_at_planned_end": False, "warnings": tags.copy(),
                },
            },
        }},
    }}


def test_knowledge_peak_keeps_the_specific_warning_and_original_exclusion():
    from copy import deepcopy
    from policies.guardian_risk import _dedupe_alarms

    packet = _knowledge_peak_packet()
    original = deepcopy(packet)
    alarms = _dedupe_alarms(_collect_alarm_signals(packet))
    assert [(item["reason_code"], item["source_path"]) for item in alarms] == [
        ("PEAK_AT_CURVE_BOUNDARY", "payload.knowledge.failure_tags")]
    assert packet == original


@pytest.mark.parametrize("change", [
    "missing_tags", "different_warning", "incomplete_window", "unexpected_end",
    "extra_diagnostic", "explicit_error", "missing_point_count", "separate_path",
])
def test_knowledge_peak_keeps_unexplained_negative_results(change):
    packet = _knowledge_peak_packet()
    report = packet["knowledge"]["knowledge_report"]["experiment_memory"]
    summary = report["metrics"]["curve_quality"]
    if change == "missing_tags":
        packet["knowledge"]["failure_tags"] = []
    elif change == "different_warning":
        report["quality"]["warnings"] = ["missing_channel"]
    elif change == "incomplete_window":
        report["metrics"]["energy_absorption_limit_reached"] = False
    elif change == "unexpected_end":
        summary["measured_end_travel_mm"] = 14.0
    elif change == "extra_diagnostic":
        summary["severity"] = "blocking"
    elif change == "explicit_error":
        summary["error"] = "missing channel"
    elif change == "missing_point_count":
        del summary["point_count"]
    else:
        packet["independent"] = {"curve_quality": dict(summary)}
    failures = [a for a in _collect_alarm_signals(packet) if a["reason_code"] == "RESULT_NOT_OK"]
    assert len(failures) == 1
    if change == "separate_path":
        assert failures[0]["source_path"] == "payload.independent.curve_quality"


@pytest.mark.parametrize(("signal", "decision"), [
    ({"safe_stop_recommended": True}, "safe_stop"),
    ({"blocks_workflow": True}, "block"),
    ({"requires_human_approval": True}, "require_human_approval"),
])
def test_knowledge_peak_does_not_mask_a_separate_gate(signal, decision):
    from policies.guardian_gate import guardian_gate

    packet = _knowledge_peak_packet()
    packet["unrelated"] = signal
    gate = guardian_gate(state=OrchestratorState(run_id="run", experiment_id="experiment",
                         mode=Mode.TEST, stage=Stage.KNOWLEDGE), stage="knowledge", phase="post", payload=packet)
    assert gate["decision"] == decision
    assert any(a["reason_code"] == "PEAK_AT_CURVE_BOUNDARY" for a in gate["alarms"])
