"""Exercise a saved single staged run through the real checkpoint, review and handoff."""
import json
from types import SimpleNamespace as NS
from unittest.mock import Mock, AsyncMock
import pytest
from app import main, saved_runs as sr, rs_startup as rs, resume_routing, workcell_review as wc
from tests.unit.test_rs_checkpoint import sample, save
from tests.unit.test_man_measured_start import pending

@pytest.mark.asyncio
@pytest.mark.usefixtures("handoff_no_external")
async def test_measured_reader_staged_resume_claims_once_before_spc(sample, monkeypatch):
    owner, run, source = sample
    state = owner._state
    spec = state.current_experiment_spec
    spec.update(lerobot_profile_id=spec["experiment_devices"]["robot"])
    for task in (spec["mtc_task"], spec["fabrication_route"]["task"], state.run_metadata["rs_preparation"]["task"]):
        task["task_id"] = "printer-scale-utm-left"
    state.run_metadata["experimental_setup_source"].update(
        settings={"settings.printer.autoejection": dict(target=spec["printer_profile_id"],
                                                        values=dict(post_print_action="lower_bed"))})
    source.write_text(json.dumps(spec))
    path = save(sample)
    from orchestrator.state import OrchestratorState, Stage
    owner._state = OrchestratorState(run_id="idle", experiment_id="different", stage=Stage.IDLE)
    detail = await sr.inspect_run(owner, run.name)
    await sr.restore(owner, run.name, detail["version"])
    live = owner._state
    assert not live.current_experiment_spec.get("workcell_transfer_review")
    prof = NS(verified=True)
    manager = NS(config=NS(profiles={spec["printer_profile_id"]:prof}), for_profile=lambda _:None)
    monkeypatch.setattr(main, "_printer_bridge_manager", lambda:manager)
    monkeypatch.setattr("device_bridges.printer_fleet.dispatch.manual_clearance", lambda _:None)
    monkeypatch.setattr(wc, "existing_printer_target", lambda _:spec["printer_profile_id"])
    monkeypatch.setattr(wc.planning_printer, "defaults", lambda *_:dict(printer_selection=spec["printer_selection"]))
    monkeypatch.setattr(main.app.state.experiment_devices,"snapshot", lambda:dict(
        revision="devices", roles={"robot":dict(policy_matches=True)}))
    monkeypatch.setattr(wc,"selection",lambda _:spec["experiment_devices"])
    monkeypatch.setattr(wc,"requirements",lambda _:(True,True))
    scale = dict(spec["cas_scale"],session_id="reconnected")
    monkeypatch.setattr(wc,"scale_binding",lambda _:scale)
    async def inspect(_,view,*args):
        view.update(routes=[spec["fabrication_route"]],utm="utm",removal=spec["removal"],
                    cas_scale=scale,flow_digest=spec["qm100t_trial"]["flow_digest"],preparation_required=True)
    monkeypatch.setattr(wc,"_inspect",inspect)
    preview = await wc.recovery(owner)
    cmd = wc.RecoveryConfirmation(revision=preview["revision"], confirmed=True, prepare_rs=True,
        transfer_fit_confirmed=True,empty_pan_confirmed=True,removal_confirmed=True)
    assert (await wc.recovery(owner, cmd))["status"] == "ready"
    assert live.current_experiment_spec["workcell_transfer_review"]["pickup_sequence"] == "staged_before_start"
    assert wc.run_inputs(owner)["pickup_sequence"] == "staged_before_start"
    tasks = []
    owner._set_planning_handoff_task = tasks.append
    owner._planning_handoff_active = lambda:bool(tasks and not tasks[-1].done())
    owner._plc_service_start_rejection = AsyncMock(return_value=None)
    owner._is_planning_test_spec = lambda _:False
    call = Mock(return_value=dict(services=pending()))
    owner._execution_context_for_owner = lambda *_:NS(tools=NS(call=call))
    owner._schedule_post_run_vllm_transition = Mock()
    owner._append_planning_message = AsyncMock()
    owner._store_planning_resume_context = Mock()
    owner._run_planning_design_stage = AsyncMock()
    async def spc(*args):
        assert path.with_suffix(".claim").is_file()
        assert live.run_metadata["rs_preparation"]["phase"] == "awaiting_printer"
        return {"pending":False}
    owner._run_planning_specimen_stage = AsyncMock(side_effect=spc)
    owner._run_planning_cycle_series = AsyncMock(return_value={"ok":True})
    ready = AsyncMock()
    monkeypatch.setattr(rs,"ensure_ready",ready)
    assert (await resume_routing.dispatch(owner))["resume_stage"] == "rs_preparation"
    assert (await resume_routing.dispatch(owner))["status"] == "already_running"
    result = await tasks[0]
    assert result["ok"], result
    ready.assert_not_awaited()
    owner._run_planning_design_stage.assert_not_awaited()
    owner._run_planning_specimen_stage.assert_awaited_once()
    call.assert_called_once_with("lerobot.manipulation.services",{})
    with pytest.raises(ValueError):
        sr.selection(run.parent,run.name)
