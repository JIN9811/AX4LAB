"""Run ownership, equipment evidence and Live session isolation. No device I/O."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from agents.core.guardian.agent import GuardianAgent
from app.bootstrap import load_runtime
from app.planning_recovery import CHECKPOINT, ResearchRecoveryConflict, restore_review
from orchestrator.state import Mode, Stage


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    c = load_runtime()
    monkeypatch.setattr(c._deps, 'run_root', tmp_path)
    return c


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["block", "pause", "allow"])
async def test_controller_step_checks_preflight_once_and_respects_pause(runtime, monkeypatch, action):
    loop = runtime._new_execution_run_loop(interval_seconds=0, on_event=None)
    state = runtime._state
    state.stage = Stage.DESIGN
    calls = []
    async def pre_run():
        calls.append("check")
        state.is_paused = action == "pause"
        return {"decision": "block" if action == "block" else "allow"}
    async def invoke(payload):
        calls.append("dispatch")
    monkeypatch.setattr(loop, "_emit_pre_run_guardian_gate", pre_run)
    monkeypatch.setattr(loop, "_compiled_graph", SimpleNamespace(ainvoke=invoke))
    await loop.step()
    if action == "block":
        assert state.stage == Stage.ERROR and calls == ["check"]
    elif action == "pause":
        state.run_metadata["orchestrator_waiting_entry"] = "entry"
        await loop.step()
        assert calls == ["check"]
        state.is_paused = False
        await loop.step()
        assert calls == ["check", "dispatch"]
    else:
        await loop.step()
        assert calls == ["check", "dispatch", "dispatch"]


@pytest.mark.asyncio
async def test_live_handoff_excludes_graph_start(runtime, monkeypatch):
    c = runtime
    entry = c._state
    gate = asyncio.Event()
    task = asyncio.create_task(gate.wait())
    c._set_planning_handoff_task(task)
    monkeypatch.setattr(c, "_run_replay", gate.wait)
    try:
        reply = await c.start(mode=Mode.REPLAY)
        assert not reply['ok']
        assert c._state is entry and c._run_task is None
    finally:
        gate.set()
        await task
        if c._run_task:
            await c._run_task


@pytest.mark.asyncio
async def test_start_is_reserved_before_first_await(runtime, monkeypatch):
    c = runtime
    entered = asyncio.Event()
    gate = asyncio.Event()
    async def precheck():
        if not entered.is_set():
            entered.set()
            await gate.wait()
    monkeypatch.setattr(c, "_plc_service_start_rejection", precheck)
    monkeypatch.setattr(c, "_run_replay", gate.wait)
    first = asyncio.create_task(c.start(mode=Mode.REPLAY))
    try:
        await asyncio.wait_for(entered.wait(), 1)
        assert not (await c.start(mode=Mode.REPLAY))['ok']
        assert not (await c._start_planning_handoff_background(goal=None, constraints={}))['ok']
    finally:
        gate.set()
        reply = await first
        if c._run_task:
            await c._run_task
    assert reply['ok']


@pytest.mark.asyncio
async def test_stop_during_start_does_not_queue_or_get_lost(runtime, monkeypatch):
    c = runtime
    before = c._state
    async def stop_while_checking():
        await c.safe_stop()
    monkeypatch.setattr(c, "_stop_managed_replay", lambda **kw: {"ok": True})
    monkeypatch.setattr(c, "_plc_service_start_rejection", stop_while_checking)
    assert not (await c.start(mode=Mode.REPLAY))["ok"]
    assert c._state is before and before.safe_stop_requested and c._run_task is None


@pytest.mark.asyncio
async def test_restore_cannot_race_with_admission(runtime, monkeypatch):
    from app import main, printer_wait_recovery
    from fastapi import HTTPException
    monkeypatch.setattr(main, "controller", runtime)
    monkeypatch.setattr(printer_wait_recovery, "restore_checkpoint", lambda *args: {"ok": True})
    runtime._admitting_execution = True
    with pytest.raises(HTTPException) as error:
        await main.restore_printer_wait_checkpoint("other")
    assert error.value.status_code == 409


def test_health_failure_does_not_hide_prior_device_alarm(runtime):
    runtime._state.device_health = {"utm": "blocking:alarm"}
    ctx = SimpleNamespace(tools=SimpleNamespace(call=lambda *args: {}))
    assert GuardianAgent()._resolve_device_health(runtime._state, ctx)["status"] == "fail"


def test_real_health_does_not_attest_unchecked_devices(runtime, monkeypatch):
    from app import main
    monkeypatch.setattr(main, '_approval_events_for_run', lambda key: {})
    ctx = SimpleNamespace(tools=SimpleNamespace(call=lambda *args: {
        "printer":{"state":"ready","ok":True}, "robot":"ready", "observed_devices":["printer"]}))
    result = GuardianAgent()._resolve_device_health(runtime._state, ctx)
    assert result["snapshot"].get("robot") != "ready"
    assert result["snapshot"]["printer"]["ok"]
    state = runtime._state.model_dump(mode="json")
    report = main._guardian_status_payload(snapshot={"state": state})["device_data_integrity"]
    observation = report["last_observation"]
    assert observation["states"] == {"printer": "ready"}
    assert observation["observed_at"]
    rows = {row["device_id"]: row for row in report["live_device_heartbeat"]}
    assert rows["printer"]["last_heartbeat"] == observation["observed_at"]
    assert "robot" not in rows
    from orchestrator.cycle_progress import record_guardian_completion
    record_guardian_completion(runtime._state)
    state = runtime._state.model_dump(mode="json")
    rows = main._guardian_status_payload(snapshot={"state": state})["device_data_integrity"]["live_device_heartbeat"]
    assert not any(row["last_heartbeat"] for row in rows)
    state["stage"] = "complete"
    final = main._guardian_status_payload(snapshot={"state": state})["device_data_integrity"]
    assert final["last_observation"]["observed_at"] == observation["observed_at"]
    state["stage"] = "design"
    assert not main._guardian_status_payload(snapshot={"state": state})["device_data_integrity"]["last_observation"]


@pytest.mark.parametrize("status", ["closed", "ready", "writing"])
def test_previous_server_id_after_another_review(runtime, tmp_path, status):
    """A second restart leaves a stored server ID distinct from the last review."""
    (tmp_path / CHECKPOINT).write_text(json.dumps(dict(
        version=1, status=status, session_id="review", token="prior")))
    current = runtime._planning_session_id
    previous = "20261212_223538_KST_planning_bae51500"
    with pytest.raises(ResearchRecoveryConflict) as error:
        restore_review(runtime, previous, limit=10)
    # This 409 is a wire contract: only a closed checkpoint permits Live
    # to re-read the controller identity. Never adopt a foreign review.
    if status == "closed":
        assert str(error.value) == "This research review is closed. Its outcome cannot be resumed from chat."
        restore_review(runtime, current, limit=10)
    else:
        assert "does not own" in str(error.value)
    assert runtime._planning_session_id == current
    assert not runtime._planning_messages


def test_closed_session_does_not_own_new_window(runtime, tmp_path):
    c = runtime
    (tmp_path / CHECKPOINT).write_text(json.dumps(dict(version=1, status="closed", session_id="old", token="done")))
    c._bind_planning_session("live-window")
    restore_review(c, c._planning_session_id, limit=10)
    with pytest.raises(ResearchRecoveryConflict):
        restore_review(c, "old", limit=10)
    with pytest.raises(ResearchRecoveryConflict):
        restore_review(c, "unrelated", limit=10)


@pytest.mark.parametrize('health', [TimeoutError(), {}, None, {"ok": False}])
def test_failed_health_read_is_not_success(runtime, health):
    def read(*args):
        if isinstance(health, Exception):
            raise health
        return health
    runtime._state.device_health = {"utm": "ready"}
    result = GuardianAgent()._resolve_device_health(runtime._state, SimpleNamespace(tools=SimpleNamespace(call=read)))
    assert result["status"] == "unknown"
    assert result["snapshot"]["utm"] == "unknown"


def test_archived_guardian_never_borrows_live_state(tmp_path, monkeypatch):
    from app import main
    monkeypatch.setattr(main, '_safe_run_dir', lambda key: tmp_path)
    monkeypatch.setattr(main, '_approval_events_for_run', lambda key: {})
    report = main._guardian_status_payload('past', snapshot={'state': {'run_id': 'current',
        'device_health': {'utm': 'ready'}, 'experiment_id': 'current-experiment'}})
    assert report['status'] == 'unavailable'
    assert report['device_data_integrity']['device_health'] == {}
    assert not report['experiment_id']


def test_idle_is_not_stop_evidence(monkeypatch):
    from app import main
    monkeypatch.setattr(main, '_approval_events_for_run', lambda key: {})
    state = dict(run_id="test", stage="complete", safe_stop_requested=True, device_health={"utm": "ready"})
    report = main._guardian_status_payload(snapshot={"state": state, "is_running": False})
    assert report["safe_stop_verification"]["verified"] is False
    assert not report["device_data_integrity"]["live_device_heartbeat"][0]["last_heartbeat"]
    state["run_metadata"] = {"safe_stop_verified": True}
    assert main._guardian_status_payload(snapshot={"state": state})["safe_stop_verification"]["verified"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize("planned", [False, True])
async def test_last_cycle_distinguishes_stop_from_success(runtime, monkeypatch, planned):
    c = runtime
    c._state.mode = Mode.TEST
    messages = []
    async def append(msg, **kwargs):
        messages.append(msg["content"])
    def loop(*, on_event, **kwargs):
        async def step():
            row = {"decision": "stop", "action": "safe_stop",
                   "termination_kind": "cycle_budget" if planned else "device_health"}
            await on_event({"type": "node.completed", "payload": {"node_id": "guardian", "status": "done",
                           "result": {"guardian": row}}})
            c._state.stage = Stage.COMPLETE
        return SimpleNamespace(step=step)
    monkeypatch.setattr(c, "_append_planning_message", append)
    monkeypatch.setattr(c, "_new_execution_run_loop", loop)
    await c._run_planning_loop_tail({}, cycle_index=15, total_cycles=15, resume_stage=Stage.GUARDIAN)
    assert ("WORKFLOW_COMPLETE" if planned else "WORKFLOW_HALTED") in messages[-1]
