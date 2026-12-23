"""Replay only the failed readiness check after a successful Design handoff."""
import asyncio
from time import monotonic
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app import main, resume_routing, rs_startup, workcell_review as wc
from app.control.design import DesignHandoff
from app.control.specimen import SpecimenPlanning
from app.planning_display import PlanningDisplay
from orchestrator.approval_binding import fingerprint
from orchestrator.runtime_payload import compact_runtime_payload
from orchestrator.state import Mode, OrchestratorState, Stage

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("handoff_no_external")]


class MergedPlanningController(DesignHandoff, SpecimenPlanning, PlanningDisplay):
    pass


async def held(monkeypatch, cause="RS is busy, inhibited or bound to another environment", total=1, *,
               design_fields=None, startup_result=None):
    controller = MergedPlanningController() if design_fields else DesignHandoff()
    state = controller._state = OrchestratorState(run_id="r", experiment_id="e", stage=Stage.DESIGN, mode=Mode.LIVE)
    boundary = dict(key="boundary", experiment_id="e", constraints={"size": 50}, previous_spec={},
                    workcell_review_required=True, status="consumed")
    state.run_metadata.update(orchestrator_planning_boundary=boundary,
                              planning_cycle_contract={"schema":"planning_cycle_contract.v1","total_cycles":total})
    boundary = state.run_metadata["orchestrator_planning_boundary"]
    task = dict(task_id="printer-scale-utm-left", revision=13, mode="planning", target="physical")
    route = dict(printer="bench", station="printer_left", task=task)
    spec = dict(specimen_id="s", fabrication_route=route, mtc_task=task, specimen_size_mm=[50]*3)
    inputs = dict(mtc_task=task, size=spec["specimen_size_mm"], experiment_devices={"robot":"rs"},
                  device_revision="devices", cas_scale={"session_id":"cas"}, schedule=dict(limit=total, routes=[route]))
    controller._run_workcell = (boundary["key"], inputs)
    controller._rs_startup_permit = (boundary["key"], monotonic()+60, fingerprint(inputs))
    controller._paths = SimpleNamespace(memory_root=None)
    tasks = []
    controller._planning_handoff_active = lambda: bool(tasks and not tasks[-1].done())
    controller._set_planning_handoff_task = tasks.append
    controller._active_safety_sources = lambda: []
    controller._error_resume_lock = asyncio.Lock()
    controller._planning_request_lock = asyncio.Lock()
    controller._plc_service_start_rejection = AsyncMock(return_value=None)
    controller._schedule_post_run_vllm_transition = Mock()
    controller._append_planning_message = AsyncMock()
    controller.planning_snapshot = lambda: {}
    controller._normalize_planning_geometry_type = lambda x: x
    controller._seed_initial_bo_design_constraints = lambda x, **kw: x
    controller._is_planning_test_spec = lambda x: False
    controller._execution_context_for_owner = lambda *_: None
    controller._store_planning_resume_context = Mock()
    controller._run_planning_specimen_stage = AsyncMock(return_value={"pending":False})
    controller._run_planning_cycle_series = AsyncMock(return_value={"ok":True})

    async def design(**kwargs):
        state.stage = Stage.SPECIMEN
        state.current_experiment_spec = spec
        if design_fields:
            spec.update(design_fields)
            controller._merge_planning_agent_data(Stage.DESIGN, {"experiment_spec": spec})
        return spec

    controller._run_planning_design_stage = AsyncMock(side_effect=design)
    monkeypatch.setattr(main.app.state.experiment_devices, "snapshot",
                        lambda: dict(revision="devices", roles={"robot":{"policy_matches":True}}))
    monkeypatch.setattr(wc, "selection", lambda root: inputs["experiment_devices"])
    monkeypatch.setattr(wc, "requirements", lambda _: (True, False))
    monkeypatch.setattr(wc, "scale_binding", lambda _: inputs["cas_scale"])

    async def inspect(owner, view, *args):
        view["routes"] = [route]

    monkeypatch.setattr(wc, "_inspect", inspect)
    if startup_result is None:
        ready = AsyncMock(side_effect=[RuntimeError(cause), None])
    else:
        from agents.manipulation import preparation
        offline = dict(services={k: dict(connected=False, state="stale")
                                 for k in ("controller", "planning", "tasks", "vision", "workcell")})
        tools = SimpleNamespace(call=Mock(side_effect=[offline, offline, startup_result]))
        controller._execution_context_for_owner = lambda *_: SimpleNamespace(tools=tools)
        monkeypatch.setattr(preparation, "select_manipulation_tool",
                            AsyncMock(return_value=dict(status="accepted", llm_used=True, scope_valid=True)))
        ready = AsyncMock(wraps=rs_startup.ensure_ready)
    monkeypatch.setattr(rs_startup, "ensure_ready", ready)
    monkeypatch.setattr(rs_startup.saved_runs, "_check_pickup_task", AsyncMock())
    result = await controller._run_admitted_series(boundary, total, None)
    assert not result["ok"] and result["failure_code"] == "RS_PREPARATION_BLOCKED"
    assert state.is_paused and controller._rs_startup_permit is None
    assert state.run_metadata["rs_preparation"]["failed_step"] == "service readiness"
    controller._run_planning_specimen_stage.assert_not_awaited()
    return controller, tasks, ready, result


async def test_readiness_retry_keeps_design_and_runs_original_chain_once(monkeypatch):
    c, tasks, ready, result = await held(monkeypatch)
    assert "RS is busy" in result["message"]
    assert (await resume_routing.dispatch(c))["resume_stage"] == "rs_preparation"
    assert (await resume_routing.dispatch(c))["status"] == "already_running"
    assert (await tasks[0])["ok"]
    assert [a.kwargs["approved"] for a in ready.await_args_list] == [True, False]
    c._run_planning_design_stage.assert_awaited_once()
    c._run_planning_specimen_stage.assert_awaited_once_with(c._state.current_experiment_spec)
    c._run_planning_cycle_series.assert_awaited_once_with(first_spec=c._state.current_experiment_spec,
                                                           design_constraints={"size":50}, start_cycle=1)
    assert not (await resume_routing.dispatch(c))["ok"] and len(tasks) == 1


@pytest.mark.parametrize("change", ["cycle","run","spec","review","plc","stop","during","lost","permit"])
async def test_stale_or_interrupted_retry_cannot_dispatch(monkeypatch, change):
    c, tasks, ready, result = await held(monkeypatch, "token SECRET 127.0.0.1")
    assert "SECRET" not in result["message"] and "127.0.0.1" not in result["message"]
    if change == "cycle": c._state.loop_count = 1
    if change == "run": c._state.run_id = "other"
    if change == "spec": c._state.current_experiment_spec["specimen_id"] = "other"
    if change == "review": c._run_workcell[1]["cas_scale"] = {}
    if change == "lost": c._run_workcell = (None, None)
    if change == "stop": c._state.safe_stop_requested = True
    if change == "permit": c._rs_startup_permit = ("other", 1, "digest")
    if change == "plc": c._plc_service_start_rejection.return_value = dict(ok=False)
    if change == "during":
        async def replace():
            c._state.experiment_id = "other"
        c._plc_service_start_rejection = replace
    assert not (await resume_routing.dispatch(c))["ok"]
    assert not tasks and c._state.is_paused
    ready.assert_awaited_once()


async def test_repeated_failure_can_recheck_but_no_startup_permit(monkeypatch):
    c, tasks, ready, _ = await held(monkeypatch)
    ready.side_effect = [RuntimeError("RS status unavailable"), None]
    assert (await resume_routing.dispatch(c))["ok"]
    assert not (await tasks[0])["ok"] and c._state.is_paused
    c._run_planning_specimen_stage.assert_not_awaited()
    assert (await resume_routing.dispatch(c))["ok"]
    assert (await tasks[1])["ok"]
    assert [a.kwargs["approved"] for a in ready.await_args_list] == [True, False, False]
    c._run_planning_design_stage.assert_awaited_once()
    c._run_planning_specimen_stage.assert_awaited_once()


async def test_preparation_resume_keeps_multispecimen_queue(monkeypatch):
    c, tasks, _, _ = await held(monkeypatch, total=3)
    queue = AsyncMock(return_value={"ok":True})
    monkeypatch.setattr("app.specimen_pipeline.run", queue)
    assert (await resume_routing.dispatch(c))["ok"]
    assert (await tasks[0])["ok"]
    queue.assert_awaited_once_with(c, c._run_workcell[1]["schedule"], c._state.current_experiment_spec, {"size":50})
    c._run_planning_specimen_stage.assert_not_awaited()


async def test_no_startup_when_permit_appears_before_task_entry(monkeypatch):
    c, tasks, ready, _ = await held(monkeypatch)
    assert (await resume_routing.dispatch(c))["ok"]
    c._rs_startup_permit = ("boundary", monotonic()+60, fingerprint(c._run_workcell[1]))
    assert not (await tasks[0])["ok"]
    c._run_planning_specimen_stage.assert_not_awaited()
    ready.assert_awaited_once()


def design_output():
    # The Design owner already bounds its output once. A second depth cap can
    # replace every one of these markers, changing the approved spec again.
    sections = [dict(points={"series": [index]}) for index in range(12)]
    result = {"model": {"geometry": {"inspection": {"views": sections}}}}
    fields = compact_runtime_payload(dict(geometry_preview=result, geometry_result=result))
    assert all(fields[key] != compact_runtime_payload(fields)[key] for key in fields)
    return fields


async def test_design_metadata_remains_exact_through_preparation_retry(monkeypatch):
    fields = design_output()
    c, tasks, _, _ = await held(monkeypatch, design_fields=fields)
    assert all(c._state.current_experiment_spec[key] == fields[key] for key in fields)
    assert (await resume_routing.dispatch(c))["resume_stage"] == "rs_preparation"
    assert (await tasks[0])["ok"]
    c._run_planning_design_stage.assert_awaited_once()
    c._run_planning_specimen_stage.assert_awaited_once()
    submitted = c._run_planning_specimen_stage.await_args.args[0]
    assert all(submitted[key] == fields[key] for key in fields)


async def test_changed_design_metadata_still_invalidates_retry(monkeypatch):
    fields = design_output()
    c, tasks, _, _ = await held(monkeypatch, design_fields=fields)
    c._state.current_experiment_spec["geometry_result"] = compact_runtime_payload(fields)["geometry_result"]
    assert not (await resume_routing.dispatch(c))["ok"]
    assert c._state.is_paused and not tasks
    c._run_planning_specimen_stage.assert_not_awaited()


@pytest.mark.parametrize("change", ["left", "right", "traceback", "token", "service", "code", "outcome", "invalid"])
async def test_planning_startup_cause_is_scoped_and_sanitized(monkeypatch, change):
    motor = "right: Motor 7 on can0" if change == "right" else "left: Motor 3 on can1"
    detail = f"Existing motor fault retained: {motor}: no fresh mode 2 status"
    row = dict(success=False, service="planning", outcome="startup_failed",
               failure_code="RS_PLANNING_STARTUP_REJECTED", message=detail,
               output="Traceback: /home/SECRET", startup_failure={"private": "SECRET"})
    if change == "traceback":
        row["message"] += "\nTraceback: SECRET"
    if change == "token":
        row["message"] = "Existing motor fault retained: SECRET"
    if change == "invalid":
        row["message"] = detail.replace("Motor 3", "Motor 9")
    if change in {"service", "code", "outcome"}:
        row["failure_code" if change == "code" else change] = "other"
    c, tasks, ready, result = await held(monkeypatch, design_fields=design_output(), startup_result=row)
    progress = c._state.run_metadata["rs_preparation"]
    if change in {"left", "right", "traceback", "token", "invalid"}:
        assert progress["failure_code"] == "RS_PLANNING_STARTUP_REJECTED"
        assert progress["outcome"] == "startup_failed"
    else:
        assert "failure_code" not in progress and "outcome" not in progress
    assert (detail in result["message"]) == (change in {"left", "right"})
    assert "SECRET" not in str(progress) + str(result)
    assert "Traceback" not in str(progress) + str(result)
    assert "Motor 9" not in str(progress) + str(result)
    assert not tasks and not progress["started"]
    ready.assert_awaited_once()


async def test_man_distinguishes_communication_from_posture_handoff(monkeypatch):
    note = "Motor feedback restored; powered joints have no verified HOLD handoff"
    row = dict(success=False, service="planning", outcome="startup_failed",
               failure_code="RS_PLANNING_STARTUP_REJECTED", message=note)
    c, tasks, _, result = await held(monkeypatch, design_fields=design_output(), startup_result=row)
    assert note in result['message'] and not tasks and c._state.is_paused
    assert c._state.run_metadata['rs_preparation']['message'] == note
