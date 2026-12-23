import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.printer_wait_recovery import resume_printer_wait, validate_boundary


def controller_fixture(one_cycle=True):
    record = {'status':'ready','run_id':'run-a','loop_id':0,'specimen_id':'sp-a','task_id':'6768','stop_after_this_cycle':one_cycle}
    binding = {'printer_profile_id': 'p1', 'resource': 'printer:test', 'revision': 'r1'}
    record['device_assignment'] = binding
    state = SimpleNamespace(run_id='run-a',loop_count=0,stage='specimen',is_paused=True,
        stop_requested=False,safe_stop_requested=False,emergency_stop_requested=False,
        current_experiment_spec={'specimen_id':'sp-a'},run_metadata={'printer_wait_recovery':record,'specimen_result':{'device_assignment':binding}})
    controller = SimpleNamespace(_state=state,_error_resume_lock=asyncio.Lock(),_planning_request_lock=asyncio.Lock(),
        _active_safety_sources=lambda:[],snapshot=lambda:{'is_running':False},_planning_handoff_active=lambda:False,
        _plc_service_start_rejection=AsyncMock(return_value=None),
        _read_specimen_printer_completion_status=AsyncMock(return_value={"selected_printer":{"profile_id":"p1"}}),
        _classify_specimen_printer_completion_status=lambda *a,**kw:{'status':'running','task_id':'6768'},
        _expected_specimen_printer_job_names=lambda *a:('job-a',),
        _await_specimen_printer_completion_before_vision=AsyncMock(return_value={'task_id':'6768'}),
        _apply_printer_completion_wait_to_specimen=lambda *a:{'printer_completion_verified':True},
        _write_planning_artifacts=lambda *a,**kw:None,_planning_tail_start_stage=lambda:'vision',
        _record_planning_orchestrator_transition=AsyncMock(),_record_planning_orchestrator_followup=AsyncMock(),
        _planning_cycle_limit=lambda s:10,_run_planning_loop_tail=AsyncMock(return_value={'ok':True,'decision':'continue'}),
        _run_planning_cycle_series=AsyncMock(return_value={'ok':True,'decision':'complete'}),
        _emit_control_event=AsyncMock(),_append_planning_message=AsyncMock())
    controller._set_planning_handoff_task = lambda task:setattr(controller,'task',task)
    return controller


@pytest.mark.asyncio
@pytest.mark.parametrize('one_cycle',[True,False])
async def test_resume_waits_then_uses_existing_tail_without_fabrication(one_cycle):
    c = controller_fixture(one_cycle)
    result = await resume_printer_wait(c)
    assert result['ok'] and result['one_cycle_only'] == one_cycle
    await c.task
    c._await_specimen_printer_completion_before_vision.assert_awaited_once()
    if one_cycle:
        c._run_planning_loop_tail.assert_awaited_once()
        c._run_planning_cycle_series.assert_not_awaited()
        assert c._state.is_paused
    else:
        c._run_planning_cycle_series.assert_awaited_once()
        c._run_planning_loop_tail.assert_not_awaited()
        assert not c._state.is_paused
    assert c._state.run_id == 'run-a'
    assert c._state.run_metadata['printer_wait_recovery']['status'] == 'cycle_finished'


@pytest.mark.asyncio
async def test_wrong_task_or_safety_cannot_resume():
    c = controller_fixture()
    c._classify_specimen_printer_completion_status=lambda *a,**k:{'status':'running','task_id':'other'}
    assert not (await resume_printer_wait(c))['ok']
    c._await_specimen_printer_completion_before_vision.assert_not_awaited()
    c._state.emergency_stop_requested = True
    assert not (await resume_printer_wait(c))['ok']
    assert c._state.emergency_stop_requested


@pytest.mark.asyncio
async def test_double_resume_does_not_create_second_workflow():
    c = controller_fixture()
    release = asyncio.Event()
    async def wait(*a):
        await release.wait()
        return {'task_id':'6768'}
    c._await_specimen_printer_completion_before_vision=wait
    assert (await resume_printer_wait(c))['ok']
    original = c.task
    c._planning_handoff_active=lambda:not c.task.done()
    assert (await resume_printer_wait(c))['status'] == 'already_resuming'
    assert c.task is original
    release.set()
    await c.task


def test_checkpoint_rejects_active_or_unproven_run():
    snapshot={'state':{'run_id':'run-a','stage':'vision'},'is_running':True}
    with pytest.raises(ValueError,match='inactive'):
        validate_boundary(snapshot,{},'run-a')
    snapshot['is_running']=False
    with pytest.raises(ValueError,match='Latest handoff'):
        validate_boundary(snapshot,{},'run-a')


@pytest.mark.asyncio
async def test_missing_binding_never_queries_default_device():
    c = controller_fixture()
    c._state.run_metadata["specimen_result"].pop("device_assignment", None)
    c._state.run_metadata["printer_wait_recovery"].pop("device_assignment", None)
    assert (await resume_printer_wait(c))["status"] == "reconciliation_required"
    c._read_specimen_printer_completion_status.assert_not_awaited()


def park_samples():
    from copy import deepcopy
    old = {"hms": [{"attr": 83952640, "code": 196610, "ts_unix": "20261119201847"}]}
    name = "d" * 32 + ".lower-bed"
    post = dict(task_id="8380", file_name=name, status="running")
    output = dict(existing_specimen=True, print_body_skipped=True, post_print_action="lower_bed",
                  published=True, post_publish_status=post, start={"published_at":"2026-12-18T18:36:34+00:00"})
    sample = dict(existing_specimen=True, specimen_id="sample", print_result=output,
                  device_assignment=dict(printer_profile_id="left", revision="1", resource="r",
                                         action=dict(run_id="run-a", specimen_id="sample")),
                  device_screen={"health": old})
    status = dict(ok=True, observation_only=True, error_fields_observed=True, device_error="0",
                  selected_printer=dict(profile_id="left"), observed_job_state="FINISH",
                  observed_job_id="8380", observed_job_file_name=name, mqtt_snapshot=dict(ok=True,state_age_sec=0),
                  device_screen=dict(job=dict(name=name, task_id="8380", state="FINISH"), health=deepcopy(old)))
    return sample, status


@pytest.mark.parametrize("change", ["unchanged", "new_alert", "job", "current_error", "age", "fault", "no_snapshot"])
def test_bound_park_only_excludes_preexisting_hms_history(change):
    from app.control.printer_wait import PrinterCompletion
    sample, live = park_samples()
    if change == "new_alert":
        live["device_screen"]["health"]["hms"][0]["ts_unix"] = "20261219102233"
    if change == "job":
        live["observed_job_id"] = "6496"
    if change == "current_error":
        live["device_error"] = "2705004002"
    if change == "age":
        live["mqtt_snapshot"]["state_age_sec"] = 100
    if change == "fault":
        live["device_screen"]["job"]["error_code"] = "live-error"
    if change == "no_snapshot":
        sample.pop("device_screen")
    assert PrinterCompletion._existing_specimen_terminal(sample,live) == (change == "unchanged")
    assert live["device_screen"]["health"]["hms"][0]["code"] == 196610


def test_checkpoint_admits_only_a_bound_failed_park_verification():
    sample, _ = park_samples()
    state = dict(run_id="run-a", stage="vision", run_metadata=dict(specimen_result=sample),
                 current_experiment_spec=dict(specimen_id="sample",existing_specimen=True))
    plan = dict(messages=[dict(ok=False, content="ValueError: Empty-bed completion not verified on the assigned printer.")])
    assert validate_boundary(dict(state=state),plan,"run-a")[2] == "8380"
    for k, v in [("post_print_action","auto_eject"),("print_body_skipped",False),("published",False)]:
        original=sample["print_result"][k]
        sample["print_result"][k]=v
        with pytest.raises(ValueError):
            validate_boundary(dict(state=state),plan,"run-a")
        sample["print_result"][k]=original


@pytest.mark.asyncio
async def test_operator_stop_before_equipment_prevents_even_one_equipment_step():
    from app.control.loop_tail import PlanningLoopTail
    from orchestrator.state import Stage, Mode
    state = SimpleNamespace(mode=Mode.LIVE, stage=Stage.VISION, is_paused=False, run_id="run-a",
        loop_count=0, current_experiment_spec={}, stop_requested=False, emergency_stop_requested=False,
        safe_stop_requested=False, run_metadata={"printer_wait_recovery": dict(
            run_id="run-a",loop_id=0,specimen_id="sample",pause_before_equipment=True)})
    loop = SimpleNamespace(step=AsyncMock(side_effect=AssertionError("must not enter equipment")))
    c=SimpleNamespace(_state=state, _planning_stage_label=lambda s:s.value,
        _is_planning_test_spec=lambda s:False, _planning_tail_stages=lambda s:{Stage.EQUIPMENT},
        _new_execution_run_loop=lambda **kw:loop, _append_planning_message=AsyncMock())
    result = await PlanningLoopTail._run_planning_loop_tail(c, {"specimen_id":"sample"},resume_stage=Stage.EQUIPMENT,pause_before_equipment=True)
    assert state.is_paused and result["decision"]=="paused_before_equipment"
    loop.step.assert_not_awaited()


@pytest.mark.asyncio
async def test_transfer_only_checkpoint_uses_vision_and_never_continues_series():
    from orchestrator.state import Stage
    c = controller_fixture()
    record = c._state.run_metadata["printer_wait_recovery"]
    record["pause_before_equipment"] = True
    c._planning_tail_start_stage = lambda: Stage.VISION
    c._run_planning_loop_tail.return_value = dict(ok=True,decision="paused_before_equipment")
    assert (await resume_printer_wait(c))["ok"]
    await c.task
    assert record["status"] == "paused_before_equipment"
    assert c._run_planning_loop_tail.await_args.kwargs["pause_before_equipment"] is True
    assert c._run_planning_loop_tail.await_args.kwargs["resume_stage"] == Stage.VISION
    c._run_planning_cycle_series.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["cleared", "persistent", "other_job", "active_fault", "wrong_file"])
async def test_lower_bed_finish_reobserves_only_matching_job_until_hms_clears(monkeypatch, case):
    from copy import deepcopy
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock
    from app.controller import MainController
    from orchestrator.state import Mode
    from device_bridges.printer_fleet import dispatch
    sample, final = park_samples()
    name = final["observed_job_file_name"]
    sample["print_result"]["upload"] = {"filename": name + ".gcode.3mf"}
    first = deepcopy(final)
    first["device_screen"]["health"]["hms"].append(dict(code=196615, attr=83886336, ts_unix="20261219102030"))
    if case == "other_job":
        first["observed_job_id"] = "different"
    if case == "active_fault":
        first["device_screen"]["health"]["error"] = 3
    if case == "wrong_file":
        first["observed_job_file_name"] = "other.lower-bed"
    before = deepcopy(first)
    c = MainController.__new__(MainController)
    c._state = SimpleNamespace(mode=Mode.LIVE, run_id="run-a", loop_count=0, run_metadata={})
    c._bound_printer = lambda _: None
    c._specimen_printer_completion_wait_required = lambda *_: True
    c._printer_completion_wait_timing = lambda *_: (None, 0)
    c.PRINTER_COMPLETION_TRANSIENT_FAILURE_LIMIT = 3
    c._read_specimen_printer_completion_status = AsyncMock(side_effect=[first]*3 if case=="persistent" else [first,final])
    c._append_planning_message = AsyncMock()
    terminal = Mock(return_value={"status": "terminal"})
    monkeypatch.setattr(dispatch, "reconcile", terminal)
    wait = c._await_specimen_printer_completion_before_vision(dict(existing_specimen=True,
            printer_profile_id="left", specimen_id="sample"), sample)
    if case=="cleared":
        result = await wait
        assert result["task_id"] == "8380" and result["poll_count"] == 2
        assert result["samples"][0]["status"] == "waiting_for_clear_status"
        terminal.assert_called_once()
    else:
        with pytest.raises(ValueError, match="Empty-bed completion not verified"):
            await wait
        assert c._read_specimen_printer_completion_status.await_count == (3 if case=="persistent" else 1)
        terminal.assert_not_called()
    assert first == before
