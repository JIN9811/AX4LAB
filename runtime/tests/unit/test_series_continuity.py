"""GUI continuations must use the admitted plan and exact non-physical stage."""
import pytest
from app.bootstrap import load_runtime
from orchestrator.state import Mode, Stage

pytestmark = pytest.mark.usefixtures("handoff_no_external")


def controller(monkeypatch, total=1):
    c = load_runtime()
    s = c._state
    s.mode = Mode.LIVE
    s.current_experiment_spec = {"specimen_id": "part-a", "material": "PLA"}
    s.run_metadata["orchestrator_planning_boundary"] = {"workcell_review_required": True, "key": "w"}
    c._run_workcell = ("w", {"schedule": {"limit": total}})
    assert c._bind_planning_cycle_contract(s.current_experiment_spec) == total
    async def message(*args, **kwargs):
        pass
    monkeypatch.setattr(c, "_append_planning_message", message)
    return c


def test_live_recovery_reuses_admitted_count_even_if_workcell_is_not_open(monkeypatch):
    c = controller(monkeypatch, 6)
    c._run_workcell = (None, None)
    monkeypatch.setattr(c, "_planning_handoff_active", lambda: True)
    assert c._planning_cycle_limit(c._state.current_experiment_spec) == 6
    assert c._capture_planning_resume_context(reason="stop")["total_cycles"] == 6
    assert c._state.run_metadata["safety_budget"]["max_loop_count"] == 6


@pytest.mark.parametrize("stage", [Stage.ANALYSIS, Stage.KNOWLEDGE, Stage.BO, Stage.GUARDIAN])
async def test_resume_postprocessing_does_not_reenter_vision_or_equipment(monkeypatch, stage):
    c = controller(monkeypatch)
    dispatched = []
    async def tail(spec, **kwargs):
        dispatched.append((kwargs.get("resume_stage"), kwargs["cycle_index"], kwargs["total_cycles"], spec))
        return {"ok": True, "decision": "continue"}
    monkeypatch.setattr(c, "_run_planning_loop_tail", tail)
    spec = c._state.current_experiment_spec
    c._state.stage = stage
    c._store_planning_resume_context(goal="measure", current_spec=spec, design_constraints={},
                                    cycle_index=1, total_cycles=1, phase="tail")
    ctx = c._capture_planning_resume_context(reason="stop")
    c._state.stage = Stage.COMPLETE
    result = await c._resume_planning_handoff_from_context(ctx)
    assert result["ok"] and dispatched == [(stage, 1, 1, spec)]


async def test_out_of_range_context_cannot_extend_an_admitted_experiment(monkeypatch):
    c = controller(monkeypatch)
    async def forbidden(*args, **kwargs):
        pytest.fail("an extra experiment was dispatched")
    monkeypatch.setattr(c, "_run_planning_cycle_series", forbidden)
    result = await c._resume_planning_handoff_from_context({
        "current_spec": c._state.current_experiment_spec, "cycle_index": 2, "total_cycles": 1,
        "interrupted_stage": "analysis", "phase": "tail"})
    assert not result["ok"] and result["status"] == "blocked"
    assert c._state.run_metadata["planning_cycle_contract"]["total_cycles"] == 1


async def test_completed_queue_does_not_fall_through_to_single_printer_runner(monkeypatch):
    c = controller(monkeypatch, 4)
    async def forbidden(*args, **kwargs):
        pytest.fail("a scheduled run must keep its queue")
    monkeypatch.setattr(c, "_run_planning_loop_tail", forbidden)
    result = await c._run_planning_cycle_series(first_spec=c._state.current_experiment_spec,
                                              design_constraints={}, start_cycle=4)
    assert not result["ok"] and "queue" in result["message"].lower()


async def test_single_cycle_resume_preserves_plan_if_current_test_defaults_change(monkeypatch):
    c = controller(monkeypatch)
    c._state.mode = Mode.TEST
    spec = {"test_mode_autofill": True, "test_total_cycles": 2, "specimen_id": "part"}
    c._bind_planning_cycle_contract(spec)
    dispatched = []
    async def series(**kwargs):
        dispatched.append(kwargs)
        return {"ok": True}
    monkeypatch.setattr(c, "_run_planning_cycle_series", series)
    result = await c._resume_planning_handoff_from_context({
        "current_spec": dict(spec, test_total_cycles=15), "cycle_index": 2,
        "interrupted_stage": "knowledge", "phase": "tail"})
    assert result["ok"] and len(dispatched) == 1
    assert dispatched[0]["first_spec"]["test_total_cycles"] == 2
    assert c._state.run_metadata["planning_cycle_contract"]["total_cycles"] == 2


@pytest.mark.parametrize("wrong_digest", [False, True])
async def test_single_bed_pickup_keeps_the_exact_post_spc_spec(monkeypatch, wrong_digest):
    """The graph tail must not restore the Design draft over SPC's verified result."""
    from device_bridges.printer_fleet.dispatch import digest
    from app.specimen_pipeline import pin

    c = controller(monkeypatch)
    s = c._state
    route = dict(station="printer_left", printer="425", task=dict(task_id="left"), camera="wrist")
    draft = pin(dict(s.current_experiment_spec, workcell_transfer_review={}), route)
    verified = dict(draft, printing_requirements={"stage": "geometry", "geometry_sha256": "b" * 64})
    s.current_experiment_spec = verified
    action = dict(run_id=s.run_id, cycle=0, specimen_id="part-a", stage="spc", operation="print",
                  attempt=1, digest=digest(draft if wrong_digest else verified))
    s.run_metadata["specimen_result"] = dict(
        specimen_id="part-a", print_job_id="p123",
        print_result=dict(published=True, support_free_trial={"layers": 250}),
        device_assignment=dict(printer_profile_id="425", station="printer_left", action=action))
    calls = []

    async def tail(spec, **kwargs):
        calls.append(spec)
        return {"ok": True, "decision": "continue"}

    monkeypatch.setattr(c, "_run_planning_loop_tail", tail)
    if wrong_digest:
        with pytest.raises(RuntimeError, match="dispatch"):
            await c._run_planning_cycle_series(first_spec=draft, design_constraints={})
        assert not calls
    else:
        result = await c._run_planning_cycle_series(first_spec=draft, design_constraints={})
        assert result["ok"] and calls == [verified]
        assert "printing_requirements" not in draft
