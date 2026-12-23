"""Real supplied SPC/ledger and real Resume, with in-memory robot status and tools."""
import asyncio
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import pytest

from tests.integration.test_supplied_workcell import admitted, position
from tests.unit.test_bambu_existing_specimen import fleet  # noqa: F401
from tests.unit.test_man_continuation import services
from app import main, rs_startup as rs, rs_after_park as late, workcell_review as wc, resume_routing
from app.control.loop_tail import PlanningLoopTail
from orchestrator.approval_binding import fingerprint
from orchestrator.state import Stage

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("handoff_no_external")]


def setup(fleet, monkeypatch):
    state = admitted(fleet)
    s = state.current_experiment_spec
    s["workcell_transfer_review"]["pickup_sequence"] = "staged_before_start"
    task, route, removal, scale = (s[k] for k in ("mtc_task", "fabrication_route", "removal", "cas_scale"))
    boundary = dict(key="cell", workcell_review_required=True)
    state.run_metadata.update(orchestrator_planning_boundary=boundary, planning_cycle_contract=dict(total_cycles=1))
    inputs = dict(experiment_devices=s["experiment_devices"], mtc_task=task, size=s["specimen_size_mm"],
                  existing_specimen=True, pickup_sequence="staged_before_start", cas_scale=scale,
                  device_revision="v", schedule=dict(limit=1, width=1, routes=[route], removal=removal),
                  qm100t_trial=s["qm100t_trial"])
    call = Mock(return_value=dict(services=services("ready")))
    ctx = NS(tools=NS(call=call))
    owner = NS(_state=state, _paths=NS(memory_root=fleet.memory_root),
               _run_workcell=("cell", inputs), _rs_startup_permit=None,
               _rs_service_review=(state.run_metadata["orchestrator_planning_boundary"], fingerprint(inputs)),
               _is_planning_test_spec=lambda _: False, _execution_context_for_owner=lambda *_: ctx,
               _active_safety_sources=lambda: [], _append_planning_message=AsyncMock(), _run_task=None,
               _planning_handoff_active=lambda: True, _plc_service_start_rejection=AsyncMock(return_value=None),
               _emit_control_event=AsyncMock(), _planning_tail_start_stage=lambda: Stage.VISION,
               _planning_stage_label=lambda _: "", _planning_tail_stages=lambda _: {Stage.VISION},
               _new_execution_run_loop=lambda **_: None)
    monkeypatch.setattr(main.app.state.experiment_devices, "snapshot", lambda: dict(
        revision="v", roles={"robot": {"policy_matches": True}}))
    monkeypatch.setattr(wc, "selection", lambda _: inputs["experiment_devices"])
    monkeypatch.setattr(wc, "requirements", lambda _: (True, True))
    monkeypatch.setattr(wc, "scale_binding", lambda _: scale)

    async def inspect(owner, view, *args, **kwargs):
        view.update(routes=[route], removal=removal, removal_identity=dict(
            removal, task_sha256="a"*64, xml_sha256="b"*64),
            flow_digest=s["qm100t_trial"]["flow_digest"], preparation_required=False)

    monkeypatch.setattr(wc, "_inspect", inspect)
    monkeypatch.setattr(rs, "verify_pickup_tasks", AsyncMock())
    return state, s, owner, call


async def test_finish_before_startup_and_resume_man_only(fleet, monkeypatch):
    state, s, owner, call = setup(fleet, monkeypatch)
    ready = AsyncMock(side_effect=[RuntimeError("RS status unavailable"), None])
    monkeypatch.setattr(rs, "ensure_ready", ready)
    await rs.before_fabrication(owner, s)
    progress = state.run_metadata["rs_preparation"]
    assert progress["after_park"] and progress["phase"] == "awaiting_printer"
    call.assert_called_once_with("lerobot.manipulation.services", {})
    ready.assert_not_awaited()
    await position(fleet, state)
    assert late.terminal(owner)["print_job_id"] == "park-1"
    event = asyncio.Event()
    owner._append_planning_message.side_effect = lambda *a, **kw: event.set()
    first = AsyncMock(side_effect=StopIterationReached)
    monkeypatch.setattr("app.control.loop_tail.step_with_scheduled_retries", first)
    job = asyncio.create_task(PlanningLoopTail._run_planning_loop_tail(owner, s))
    await asyncio.wait_for(asyncio.wait([job, asyncio.create_task(event.wait())],
                                       return_when=asyncio.FIRST_COMPLETED), 3)
    if job.done():
        await job
    assert state.is_paused and progress["phase"] == "blocked"
    first.assert_not_awaited()
    assert (await resume_routing.dispatch(owner))["status"] == "resumed"
    with pytest.raises(StopIterationReached):
        await asyncio.wait_for(job, 3)
    assert not state.is_paused and ready.await_count == 2
    assert late.terminal(owner)["print_job_id"] == "park-1"
    assert progress["phase"] == "ready" and "after_park" not in progress
    assert rs.verify_pickup_tasks.await_count == 2
    first.assert_awaited_once()


class StopIterationReached(Exception):
    pass


async def test_busy_still_blocks_before_printer(fleet, monkeypatch):
    state, s, owner, call = setup(fleet, monkeypatch)
    call.return_value = dict(services=services("busy"))
    with pytest.raises(rs.PreparationError, match="busy"):
        await rs.before_fabrication(owner, s)
    assert "after_park" not in state.run_metadata["rs_preparation"]


async def test_other_runs_keep_original_order(fleet, monkeypatch):
    state, s, owner, call = setup(fleet, monkeypatch)
    state.run_metadata["planning_cycle_contract"]["total_cycles"] = 2
    ready = AsyncMock()
    monkeypatch.setattr(rs, "ensure_ready", ready)
    await rs.before_fabrication(owner, s)
    ready.assert_awaited_once()
    call.assert_not_called()
    assert "after_park" not in state.run_metadata["rs_preparation"]


@pytest.mark.parametrize("changed", ["off_home", "busy", "moving", "off_unconfirmed", "clear"])
async def test_feedback_reader_has_no_dispatch_authority(fleet, monkeypatch, changed):
    from tests.unit.test_man_planning_start_failure import handoff
    from device_bridges.lerobot import owner_status
    import time
    state, s, owner, call = setup(fleet, monkeypatch)
    rows = services("ready")
    rows.update(controller=dict(connected=True, interrupted=True, enabled=False),
                tasks=dict(connected=False), vision=dict(connected=False), planning=dict(connected=False))
    call.return_value = dict(services=rows)
    ctx = owner._execution_context_for_owner()
    data = dict(pid=222, enabled=False, manual_enable=True, planning_support=True,
                tracking=dict(left=False, right=False), support_torque={}, commanded_velocity={},
                last_submitted_arm_rad={}, last_accepted_reference_rad={}, references=0,
                local_trajectory=False, local_trajectories={}, feedback_errors={},
                timestamp=time.time(), recovery=dict(busy=False, phase="IDLE"))
    handoff(NS(t=time.time()-1.6, fault="previous", old=dict(first_fault_timing={}), before={},
               after={}, lifecycle={}, result={}, data=data))
    provider = NS(can_status=lambda: dict(ready=True, pair=data["adapter_serials"]))
    ctx.tools.resource = lambda _: NS(rebot_provider=provider)
    monkeypatch.setattr(owner_status, "controller", lambda *_: dict(
        owner="registered_controller", controller_pid=222, fault=data["fault"]))
    monkeypatch.setattr(owner_status, "snapshot", lambda _: data)
    if changed == "off_home":
        data["raw"]["left"][5] = 0.55
    if changed == "busy":
        rows["tasks"]["status"] = dict(active_run="foreign")
    if changed == "moving":
        data["tracking"]["right"] = True
    if changed == "off_unconfirmed":
        data["off_unconfirmed"] = ["left"]
    if changed != "clear":
        with pytest.raises(rs.PreparationError):
            await rs.before_fabrication(owner, s)
        return
    claim = Mock()
    monkeypatch.setattr("app.rs_checkpoint.claim", claim)
    state.run_metadata["rs_preparation_restore"] = "saved"
    await rs.before_fabrication(owner, s)
    claim.assert_called_once_with(owner, state)
    call.assert_called_once_with("lerobot.manipulation.services", {})
    assert "rs_preparation_restore" not in state.run_metadata
    await position(fleet, state)
    event = asyncio.Event()
    owner._append_planning_message.side_effect = lambda *a, **kw: event.set()
    job = asyncio.create_task(late.prepare(owner))
    await asyncio.wait_for(event.wait(), 3)
    assert state.is_paused
    assert "no verified HOLD" in state.run_metadata["rs_preparation"]["message"]
    call.return_value = dict(services=services("ready"))
    assert (await resume_routing.dispatch(owner))["status"] == "resumed"
    await asyncio.wait_for(job, 3)
    assert state.run_metadata["rs_preparation"]["phase"] == "ready"
    assert all(c.args[0] == "lerobot.manipulation.services" for c in call.call_args_list)
    claim.assert_called_once()


@pytest.mark.parametrize("changed", ["receipt", "claim", "fixture", "review", "task"])
async def test_edited_or_foreign_handoff_blocks_before_man(fleet, monkeypatch, changed):
    state, s, owner, call = setup(fleet, monkeypatch)
    ready = AsyncMock()
    monkeypatch.setattr(rs, "ensure_ready", ready)
    await rs.before_fabrication(owner, s)
    await position(fleet, state)
    if changed == "receipt":
        state.run_metadata["specimen_result"]["printer_completion_wait"]["last_status"]["state"] = "RUNNING"
    if changed == "claim":
        with late.Workcell(fleet.memory_root).transaction() as db:
            db.execute("UPDATE claims SET status='released'")
    if changed == "fixture":
        late.Workcell(fleet.memory_root).begin_manual("rs.run.start")
    if changed == "review":
        s["workcell_transfer_review"].pop("pickup_sequence")
    if changed == "task":
        owner._run_workcell[1].pop("mtc_task")
    with pytest.raises(rs.PreparationError):
        await rs.before_fabrication(owner, s, after_park=state.run_metadata["rs_preparation"]["after_park"])
    ready.assert_not_awaited()
