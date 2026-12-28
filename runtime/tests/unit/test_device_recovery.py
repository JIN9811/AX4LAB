"""Offline owner reattachment. No printer, robot, serial or test start may be issued here."""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from app import device_recovery as recovery
from app.controller import MainController
from experiments import transfer_mass
from tests.unit.test_printer_status_completion import sample
from tests.unit.test_saved_runs import controller, idle


def packet(printer="printer-A", part="part", task="42", cycle=0):
    return dict(specimen_id=part, printer_path="installed_printer",
        device_assignment=dict(printer_profile_id=printer, revision="r", resource="device-"+printer,
                               action=dict(run_id="run-A", specimen_id=part, cycle=cycle)),
        print_result=dict(published=True, post_publish_status=dict(
            task_id=task, status="running", file_name=part+".gcode.3mf")))


def fresh(*, printer="printer-A", part="part", task="42", state="FINISH"):
    return sample(state, job=part, task=task, mqtt_snapshot=dict(ok=True, state_age_sec=.1),
                  selected_printer=dict(profile_id=printer))


def fixture(tmp_path):
    c, queue = controller(tmp_path)
    c._state.is_paused = False
    c._planning_session_id = c._state.run_id
    run = c._deps.run_root / c._state.run_id
    c._planning_transcript_path = lambda: run/"live_planning_transcript.jsonl"
    c._classify_specimen_printer_completion_status = MainController._classify_specimen_printer_completion_status
    c._read_specimen_printer_completion_status = AsyncMock(return_value=fresh())
    c._deps.logging_config = {}
    return c, queue, run


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["ok", "other_job", "other_printer", "stale_queue", "manual_pause"])
async def test_restart_observes_once_without_republishing(tmp_path, case):
    c, queue, run = fixture(tmp_path)
    rows = queue.rows()
    rows[0]["packet"] = packet()
    with queue.transaction() as db:
        db.execute("UPDATE specimen_pipeline SET body=? WHERE series=?",
                   (json.dumps(rows[0]), queue.key))
    await recovery.arm(c, pending=rows)
    pointer = recovery._pointer(c)
    assert recovery.status(c)["observing"]
    first = pointer.stat()
    await recovery.arm(c, pending=rows)
    assert pointer.stat() == first
    idle(c)
    c._armed_print = None
    if case == "other_printer":
        c._read_specimen_printer_completion_status.return_value = fresh(printer="printer-B")
    elif case == "other_job":
        c._read_specimen_printer_completion_status.return_value = fresh(task="99")
    elif case == "stale_queue":
        queue.move(1, "ready")
    elif case == "manual_pause":
        c._state.is_paused = True
    await asyncio.wait_for(recovery.on_startup(c), 2)
    if case == "ok":
        assert recovery.status(c)["restart"]["status"] == "complete"
        assert c._state.run_id == "run-A" and c._state.is_paused and not c._run_workcell
        assert queue.rows()[0]["status"] == "printing"
        recovery.retire(c)
        assert not pointer.exists()
    else:
        assert c._state.run_id == "new"
    assert c._read_specimen_printer_completion_status.await_count == (0 if case in ("manual_pause", "stale_queue") else 1)


@pytest.mark.asyncio
async def test_single_print_recovers_original_artifact_and_id(tmp_path):
    c, _, run = fixture(tmp_path)
    c._state.run_metadata.clear()
    artifact = run/"part.gcode.3mf"
    artifact.write_bytes(b"original gcode")
    spc = dict(packet(), slicer_result={"sliced_artifact_path": str(artifact)})
    result = run/"runtime/loops/loop-000001/specimen_agent/attempt-000001/result.json"
    result.parent.mkdir(parents=True)
    result.write_text(json.dumps(dict(data=dict(specimen_result=spc))))
    await recovery.arm(c, specimen=spc)
    assert not c._state.is_paused
    idle(c)
    await recovery.recover(c)
    assert c._state.is_paused and c._state.run_metadata["printer_wait_recovery"]["task_id"] == "42"


@pytest.mark.asyncio
async def test_bound_printer_recovers_transport_in_place(tmp_path, monkeypatch):
    c = MainController.__new__(MainController)
    c._state = controller(tmp_path)[0]._state
    c._state.is_paused = False
    c._active_safety_sources = lambda: {}
    c._bound_printer = lambda _: object()
    c._append_planning_message = AsyncMock()
    c._read_specimen_printer_completion_status = AsyncMock(side_effect=[
        TimeoutError(), ConnectionResetError(), fresh(state="RUNNING"), fresh()])
    c._printer_completion_wait_timing = lambda *a: (None, .01)
    c.PRINTER_COMPLETION_TRANSIENT_FAILURE_LIMIT = 2
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    monkeypatch.setattr("device_bridges.printer_fleet.dispatch.reconcile", lambda *a: {"status": "finished"})
    result = await c._await_specimen_printer_completion_before_vision(c._state.current_experiment_spec, packet())
    assert result["status"] == "complete" and result["poll_count"] == 4 and result["task_id"] == "42"
    assert c._state.run_metadata["printer_connections"]["printer-A"]["status"] == "recovered"


def test_cas_signed_drift_and_gross_use_independent_windows():
    import time
    now = time.time()
    rows = [dict(sequence=i, received_at=now+i-3, kind="measurement", valid=True,
                 values=dict(weight=v), units=dict(weight="mg")) for i,v in enumerate((-40,-50,0), 1)]
    assert transfer_mass.tare_offset_g(rows, now) == -.04
    with pytest.raises(ValueError):
        transfer_mass._window(rows, now)
    for r in rows:
        r["values"]["weight"] = -500
    with pytest.raises(ValueError):
        transfer_mass.tare_offset_g(rows, now)


@pytest.mark.asyncio
async def test_mtc_transport_gap_only_retries_status(monkeypatch):
    from agents.manipulation.saved_task import execute
    from tests.unit.test_scoped_execution_reliability import state, command
    s, job = state(), "c"*32
    calls = AsyncMock(side_effect=[dict(ok=True, robot_run_id=job, status="RUNNING"),
                                  ConnectionResetError(), dict(ok=True, robot_run_id=job, status="SUCCEEDED")])
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    result = await execute(SimpleNamespace(_call_tool=calls), s, None, command())
    assert result["ok"]
    assert [call.args[1].split(".")[-1] for call in calls.await_args_list] == ["start", "status", "status"]
    assert s.run_metadata["mtc_execution"]["observation_recovery"]["status"] == "recovered"


@pytest.mark.asyncio
async def test_qm_zero_is_local_to_the_measurement_stream(monkeypatch):
    from tests.unit.test_qm100t_zero_readback import rig
    from agents.equipment.qm100t_cycle import Cycle
    cycle, _, _, _, clock = rig(monkeypatch, lambda _: .04)
    cycle.state.run_metadata = {}
    receipt = await cycle.wait_zero(100.)
    assert receipt["calibration"]["offset_kgf"] == .04
    raw = await cycle.read()
    raw["values"]["load"] = 1.04
    raw["units"].update(disp1="mm", disp2="mm")
    raw["valid"] = True
    cycle.session = None
    cycle.reader = lambda: dict(ok=True, measurement=raw)
    assert (await Cycle.read(cycle))["values"]["load"] == 1.04
    assert cycle.measurement_evidence["load_above_zero_kgf"] == 1.
    raw["serial_session_id"] = "new"
    await Cycle.read(cycle)
    assert "load_above_zero_kgf" not in cycle.measurement_evidence
    assert "qm_load_zero" not in cycle.state.run_metadata


@pytest.mark.asyncio
async def test_two_lanes_resume_as_one_watch_and_operator_pause_withdraws(tmp_path, monkeypatch):
    from orchestrator.approval_binding import fingerprint
    c, queue, run = fixture(tmp_path)
    route = dict(printer="printer-B", station="B")
    queue.plan["routes"].append(route)
    queue.digest = fingerprint(queue.plan)
    with queue.transaction() as db:
        review = json.loads(db.execute("SELECT body FROM workcell_reviews").fetchone()[0])
        review["inputs"]["schedule"] = queue.plan
        db.execute("UPDATE workcell_reviews SET id=?, body=?", (fingerprint(review), json.dumps(review)))
        c._state.run_metadata["orchestrator_planning_boundary"]["workcell_review_id"] = fingerprint(review)
        row = json.loads(db.execute("SELECT body FROM specimen_pipeline").fetchone()[0])
        row["packet"] = packet()
        db.execute("UPDATE specimen_pipeline SET body=?, revision=?", (json.dumps(row), queue.digest))
    queue.reserve(dict(specimen_id="two"), route, {})
    queue.move(2, "printing", packet=packet("printer-B", "two", "43", 1))
    await recovery.arm(c, pending=queue.rows())
    idle(c)
    c._armed_print = None
    c._read_specimen_printer_completion_status = AsyncMock(side_effect=[
        fresh(state="RUNNING"), fresh(printer="printer-B", part="two", task="43"),
        fresh(), fresh(printer="printer-B", part="two", task="43")])
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    await recovery.recover(c)
    result = recovery.status(c)
    assert result["restart"]["status"] == "complete"
    assert not result["observing"]
    assert [job["task_id"] for job in result["restart"]["printers"]] == ["42", "43"]
    assert c._planning_message_total == 1 and c._state.is_paused
    c._emit_control_event = AsyncMock()
    await MainController.pause(c)
    assert not recovery.status(c)["observing"]
    assert not recovery._pointer(c).exists() and (run/"recovery/queue.json").exists()


def test_interrupted_completion_does_not_train_the_slicer_clock():
    from experiments.workcell_estimates import observed
    from experiments.workcell_model import duration_ratios
    timing = dict(fabrication_started="2026-12-28T13:00:00", fabrication_finished="2026-12-28T15:00:00")
    assert observed(dict(timing, status="accepted", finish_after_gap=True), ()) == {}
    sample = dict(profile="A", printer="one", duration_ratio=1.1, printer_revision="v2")
    assert duration_ratios([sample, dict(sample, printer_revision="v1"), dict(sample, printer="other"),
        dict(sample, failed=True), dict(sample, observed_after_gap=True)], "one", "A", "v2") == [1.1]


def test_serial_after_gap_rechecks_reference_even_when_usb_session_is_unchanged():
    from tests.unit.test_qm100t_measurement_fallback import rig
    receiver, calls, read = rig()
    assert read()["measurement"]["source"] == "serial_auxiliary"
    receiver.connected = False
    assert read()["measurement"]["source"] == "windows_native"
    receiver.connected = True
    receiver.measurement["values"]["disp2"] += 2
    assert read()["measurement"]["source"] == "windows_native"
    assert len(calls) == 3
