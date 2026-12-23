"""Reboot boundaries must survive a fresh controller without granting equipment access."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
import json
from types import SimpleNamespace

import pytest
from app import result_continuation as rc, saved_runs
from app.control.loop_tail import PlanningLoopTail
from orchestrator.state import Mode, OrchestratorState, Stage


def specimen_state(stage=Stage.ANALYSIS):
    return OrchestratorState(run_id="run", experiment_id="experiment", mode=Mode.LIVE, stage=stage,
        current_experiment_spec={"specimen_id": "part", "qm100t_trial": {"test_no": "A"}},
        run_metadata={"planning_cycle_contract": {"schema": "planning_cycle_contract.v1", "total_cycles": 1},
                      "equipment_handoff": {"sha256": "a" * 64}, "fixture_release": {"released": True}})


class Tail(PlanningLoopTail):
    def __init__(self):
        self._state = specimen_state(Stage.VISION)
        self.order = []
        self.progress = iter([Stage.ANALYSIS, Stage.KNOWLEDGE, Stage.BO, Stage.GUARDIAN, Stage.COMPLETE])

    def _new_execution_run_loop(self, **kw):
        self.event = kw["on_event"]
        return self

    def _planning_tail_stages(self, stage):
        return set(Stage)

    def _planning_stage_label(self, stage, module_runtime=None):
        return stage.value

    def _is_planning_test_spec(self, spec):
        return False

    async def _broadcast_event(self, event):
        assert event["type"] == "node.completed"

    def _module_runtime_for_stage(self, *args):
        return {}

    def _planning_agent_from_payload(self, payload):
        return "guardian_agent"

    def _format_planning_stage_message(self, *args):
        return "completed"

    def _planning_stage_role(self, *args):
        return "guardian"

    async def _append_planning_message(self, packet, **kw):
        self.order.append(kw["message"])

    async def step(self):
        before = self._state.stage
        self.order.append(before.value)
        self._state.stage = next(self.progress)
        if before == Stage.GUARDIAN:
            self._state.loop_count = 1
            await self.event({"type": "node.completed", "event_type": "node.completed", "node_id": "guardian",
                              "payload": {"node_id": "guardian", "result": {"guardian": {"decision": "continue"}}}})


async def test_ordinary_live_handoffs_save_progress_without_pausing_or_repeating(monkeypatch):
    c = Tail()
    written = []
    async def record(controller, previous, *, cycle_index, total_cycles):
        assert controller is c and not c._state.is_paused and cycle_index == total_cycles == 1
        written.append((previous.value, c._state.stage.value))
    monkeypatch.setattr(rc, "after_transition", record)
    await c._run_planning_loop_tail(c._state.current_experiment_spec, resume_stage=Stage.VISION)
    assert written == list(zip(("vision", *rc.STAGES), (*rc.STAGES, "complete")))
    assert c.order[:5] == ["vision", *rc.STAGES]
    assert c._state.stage == Stage.COMPLETE and not c._state.is_paused


@dataclass
class Context:
    tools: object


class Controller:
    def __init__(self, root):
        self._deps = SimpleNamespace(agent_context=Context(object()), run_root=root)
        self._state = specimen_state()
        self._state.is_paused = True
        self._error_resume_lock = asyncio.Lock()
        self._planning_request_lock = asyncio.Lock()
        self._admitting_execution = False
        self._state.run_metadata[rc.KEY] = {"stage": "analysis", "version": "b" * 64, "graph": "pinned"}
        self.events = []
        self.actions = []

    def _planning_handoff_active(self):
        return bool(getattr(self, "task", None) and not self.task.done())

    def _set_planning_handoff_task(self, task):
        self.task = task

    def _active_safety_sources(self):
        return []

    async def _plc_service_start_rejection(self):
        return None

    async def _emit_control_event(self, event, *args, **kwargs):
        self.events.append(event)

    def _is_planning_test_spec(self, spec):
        return False

    async def _run_planning_loop_tail(self, spec, **kwargs):
        self.actions.append(kwargs)
        tools = self._deps.agent_context.tools
        for name in ("equipment.pyautogui.run", "lerobot.rollout.start", "printer.prepare", "scale.zero"):
            with pytest.raises(ValueError):
                tools.call(name, {})
        self._state.stage = Stage.COMPLETE
        self._state.loop_count += 1
        return {"ok": True, "decision": "continue"}


@pytest.mark.parametrize("mutation", ["none", "changed", "safety", "graph", "approval", "claimed"])
async def test_fresh_resume_revalidates_and_limits_devices(tmp_path, monkeypatch, mutation):
    c = Controller(tmp_path)
    saved = c._state.model_copy(deep=True)
    prior = c._deps.agent_context
    (tmp_path / "run/recovery").mkdir(parents=True)
    monkeypatch.setattr(rc, "load", lambda *args: (saved, {}))
    monkeypatch.setattr(rc, "_graph", lambda *args, **kwargs: "changed" if mutation == "graph" else "pinned")
    if mutation == "changed":
        c._state.current_experiment_spec["specimen_id"] = "other"
    if mutation == "safety":
        c._state.safe_stop_requested = True
    if mutation == "approval":
        c._state.run_metadata["approval_blocked_stage"] = "analysis"
    if mutation == "claimed":
        rc._claim(tmp_path / "run/recovery/results.json", "b" * 64).touch()
    from app.controller import MainController
    reply = await MainController.resume(c)
    if mutation != "none":
        assert not reply["ok"] and not c.actions
        return
    assert reply["ok"] and reply["status"] == "postprocessing"
    await c.task
    assert c._deps.agent_context is prior and not c._state.is_paused
    assert c.actions == [dict(cycle_index=1, total_cycles=1, resume_stage=Stage.ANALYSIS)]
    assert rc._claim(tmp_path / "run/recovery/results.json", "b" * 64).exists()


def test_opening_a_held_run_refreshes_only_the_view():
    from app.bootstrap import load_runtime
    controller = load_runtime()
    state = controller._state = specimen_state(Stage.BO)
    state.is_paused = True
    state.run_metadata["orchestration_plans"] = [{"plan_id": "archived-v1"}]
    state.run_metadata[rc.KEY] = {"version": "f" * 64}
    controller._bind_planning_session(None)
    previous = state.model_dump(mode="json")
    frame = controller.snapshot()
    controller.planning_snapshot()
    controller.display_snapshot()
    assert state.model_dump(mode="json") == previous
    meta = frame["state"]["run_metadata"]
    assert meta["latest_orchestration_plan"]["route"][0]["stage"] == "bo"
    assert len(meta["orchestration_plans"]) == 2
    assert meta["latest_orchestration_plan"]["serial_physical_actions"] == []


async def test_published_gate_retains_only_this_attempts_verified_completion(tmp_path):
    from tests.unit.test_experiment_progress import guardian_runtime, campaign
    state = campaign()
    loop, _ = guardian_runtime(state, tmp_path)
    await loop.step()
    meta = state.run_metadata
    gate = meta["guardian_gates"][-1]
    completion = gate["audit_log"]["agent_completion"]
    assert completion["validated"] and completion["status"] == "completed"
    assert meta["guardian_agent_payload"]["guardian_gate"] == gate
    assert meta["last_stage_payload"]["data"]["guardian_gate"] == gate


def test_private_cursor_is_forward_only_and_never_resurrects_a_claimed_run(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    path = run / "recovery/results.json"
    state = specimen_state()
    body = dict(schema=rc.SCHEMA, identity=rc._identity(state), stage="analysis")
    rc._write(run, body)
    assert rc._read(path) == body
    rc._write(run, dict(body, stage="knowledge"))
    with pytest.raises(ValueError):
        rc._write(run, body)
    with pytest.raises(ValueError):
        rc._write(run, dict(body, stage="bo", identity={"run_id": "different"}))
    envelope = json.loads(path.read_bytes())
    envelope["body"]["stage"] = "bo"
    path.write_text(json.dumps(envelope))
    with pytest.raises(ValueError):
        rc._read(path)
    rc._claim(path, "a" * 64).touch()
    path.unlink()
    old = path.with_name("qm_analysis.json")
    old.touch(mode=0o600)
    with pytest.raises(ValueError):
        saved_runs.selection(tmp_path, "run")


def test_missing_sealed_mass_does_not_create_a_fresh_database(tmp_path, monkeypatch):
    from experiments import transfer_mass
    from orchestrator.approval_binding import fingerprint
    state = specimen_state()
    state.run_metadata["mtc_execution"] = {"robot_run_id": "r"}
    monkeypatch.setattr(transfer_mass, "_scope", lambda _: {"trial": "A"})
    monkeypatch.setattr(transfer_mass, "_sample", lambda _: {"job": "j"})
    proof = dict(identity={"trial": "A"}, robot_run_id="r", sample_hash=fingerprint({"job": "j"}))
    state.run_metadata["transfer_mass"] = {**proof, "sha256": fingerprint(proof)}
    with pytest.raises(ValueError, match="CAS receipt"):
        transfer_mass.require(state, tmp_path)
    assert not (tmp_path / "device_claims.sqlite3").exists()


def test_all_sealed_mass_readers_verify_the_existing_trial_without_allocating_claims(tmp_path, monkeypatch):
    import sqlite3
    from contextlib import closing
    from experiments import transfer_mass
    from orchestrator.approval_binding import fingerprint
    state = specimen_state()
    state.run_metadata["mtc_execution"] = {"robot_run_id": "r"}
    monkeypatch.setattr(transfer_mass, "_scope", lambda _: {"trial": "A"})
    monkeypatch.setattr(transfer_mass, "_sample", lambda _: {"job": "j"})
    proof = dict(identity={"trial": "A"}, robot_run_id="r", sample_hash=fingerprint({"job": "j"}))
    seal = state.run_metadata["transfer_mass"] = {**proof, "sha256": fingerprint(proof)}
    with closing(sqlite3.connect(tmp_path / "device_claims.sqlite3")) as db:
        db.execute("CREATE TABLE mass_receipts(identity TEXT PRIMARY KEY, hash TEXT, body TEXT)")
        db.execute("INSERT INTO mass_receipts VALUES(?,?,?)",
                   (fingerprint(proof["identity"]), seal["sha256"], json.dumps(proof)))
        db.commit()
        assert transfer_mass.require(state, tmp_path) == seal
        assert db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall() == [("mass_receipts",)]
        db.execute("UPDATE mass_receipts SET body='{}'")
        db.commit()
        with pytest.raises(ValueError, match="CAS receipt"):
            transfer_mass.require(state, tmp_path)


def test_final_result_tools_are_shared_and_do_not_expose_devices():
    from app.run_recovery import FinalReviewTools
    calls = []
    tools = FinalReviewTools(SimpleNamespace(call=lambda name, payload: calls.append(name)))
    tools.call("device.health", {})
    assert "device.health" in tools.list_tools()
    for name in ("equipment.pyautogui.run", "printer.prepare", "scale.zero", "manipulation.move"):
        with pytest.raises(ValueError):
            tools.call(name, {})
    assert tools.resource("serial.existing_owner") is None
    assert calls == ["device.health"]


@pytest.mark.parametrize("kind", ["results", "qm_analysis", "qm_knowledge", "qm_bo"])
async def test_preparing_a_result_only_session_never_loads_device_programs(tmp_path, monkeypatch, kind):
    from app import run_programs
    c = Controller(tmp_path)
    stopped = c._state.model_copy(deep=True)
    monkeypatch.setattr(run_programs, "read", lambda *args: (stopped, kind, "same", None))
    checked = []

    async def check(services, saved, guard, token):
        assert token == "same"
        guard()
        assert saved == stopped
        checked.append("model")
        return run_programs.item(True, "ready")

    def forbidden(*_args, **_kwargs):
        pytest.fail("Results must not start the camera or robot")

    monkeypatch.setattr(run_programs, "models", check)
    monkeypatch.setattr(run_programs, "robot", forbidden)
    services = SimpleNamespace(controller=c, _utm_runtime_bridge=forbidden,
                               _plc_bridge_service=lambda: SimpleNamespace(status=lambda: {"plc_layer_active": False}))
    summary = await run_programs.programs(services, "run", "same")
    assert summary["ready"] and summary["actuation_performed"] is False
    assert list(summary["programs"]) == checked == ["model"]
