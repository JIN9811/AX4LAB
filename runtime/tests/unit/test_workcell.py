"""Workcell checks use temporary journals and no device transports."""
import json
from types import SimpleNamespace

import pytest


def test_journal_only_complete_display_tail_can_follow_pinned_turn(tmp_path):
    from app import planning_recovery as recovery
    log = tmp_path / "structured.jsonl"
    base = b'{"review":1}\n'
    log.write_bytes(base)
    pin = dict(run_id="run1", journal_end=recovery._journal_end(log))
    row = dict(level="INFO", layer="system", run_id="run1", event_type="operator.report.chat_expanded",
               payload=dict(action="chat_expanded", run_id="run1", runtime_event_type="operator.report.chat_expanded",
                            operator_source="live_gui", status="recorded"))
    line = json.dumps(row).encode() + b"\n"
    log.write_bytes(base + line)
    assert recovery.journal_matches(log, pin)
    for data in [base + line[:-1], base + line + b'{"control":1}\n', base.replace(b"1", b"2") + line,
                 base + line.replace(b"run1", b"run2"), base + line.replace(b"INFO", b"ERROR"),
                 base + line.replace(b"chat_expanded", b"rerun_requested"), base + b"null\n"]:
        log.write_bytes(data)
        assert not recovery.journal_matches(log, pin)


def test_display_event_has_own_journal_without_hiding_controls(tmp_path, monkeypatch):
    from app import main
    c = main.controller
    from logging_system.logger_factory import build_logger_bundle
    bundle = build_logger_bundle(run_id="display", run_root=tmp_path, logging_config={})
    monkeypatch.setattr(c, "_logger_bundle", bundle)
    event = dict(run_id="display", event_type="operator.report.chat_collapsed", level="INFO",
                 payload=dict(operator_source="live_gui", status="recorded", action="chat_collapsed"))
    c._log_controller_event(event)
    c._log_controller_event(dict(event, event_type="operator.report.rerun_requested"))
    view = (bundle.run_dir / "display_events.jsonl").read_text()
    journal = bundle.json_log_path.read_text()
    assert "chat_collapsed" in view and "rerun_requested" not in view
    assert "operator.report.chat_collapsed" not in journal and "rerun_requested" in journal


def devices():
    return {"roles": {"robot": {"selected": "rebot_b601_rs", "policy_matches": True},
                      "utm": {"selected": "press"},
                      "printer": {"policy": "auto", "allowed": ["p1","p2"], "selected": "p1",
                                  "options": [dict(profile_id=p, station=s, enabled=True, verified=True,
                                                   read_only=p == "p2") for p,s in
                                              [("p1","printer_left"),("p2","printer_right")]]}}}


def test_route_does_not_use_read_only_station_or_fake_rs_clearance(tmp_path):
    from experiments.workcell import route
    snapshot = devices()
    view = route(snapshot, tmp_path)
    assert [r["source"] for r in view["routes"]] == ["printer_left"]
    assert view["routes"][0]["target"] == "utm_platen"
    assert view["clearance"]["target"] == "disposal"
    assert "RS_CLEARANCE_TASK_REQUIRED" in view["reasons"]
    assert not view["dispatch_allowed"]
    snapshot["roles"]["printer"]["options"][0]["verified"] = False
    assert "NO_VERIFIED_PICKUP" in route(snapshot, tmp_path)["reasons"]


def sample(run="one"):
    return SimpleNamespace(run_id=run, loop_count=1, mode="live",
        current_experiment_spec=dict(specimen_id="cube", experiment_devices=dict(robot="omx", utm="press")),
        run_metadata={})


def test_different_process_ownership_and_unknown_response_hold(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from experiments.workcell import Workcell, Busy, route
    def start(run):
        try:
            return Workcell(tmp_path).begin(sample(run), "manipulation")
        except Busy:
            return None
    with ThreadPoolExecutor(2) as pool:
        winners = [x for x in pool.map(start, ["a","b"]) if x]
    assert len(winners) == 1
    ticket = winners[0]
    assert "utm_platen" in route(devices(), tmp_path)["occupied"]
    with pytest.raises(Busy):
        Workcell(tmp_path).begin(sample(ticket["run_id"]), "manipulation")
    Workcell(tmp_path).finish(ticket, "unknown")
    with pytest.raises(Busy):
        Workcell(tmp_path).begin(sample("other"), "equipment")
    with pytest.raises(Busy):
        Workcell(tmp_path).begin(sample(ticket["run_id"]), "equipment")


@pytest.mark.asyncio
async def test_rs_pickup_release_needs_measured_route_and_current_placement(tmp_path, monkeypatch):
    from experiments.workcell import Workcell, Busy
    from tests.unit.test_vision_pickup_handoff import assigned, observe, transfer_request, completed_transfer
    from tests.unit.test_planning_workcell_handoffs import finish
    from utils.utm_clear_cycle import scope
    s = assigned()
    w = Workcell(tmp_path)
    packet = s.run_metadata["specimen_result"]
    assignment = packet["device_assignment"]
    assignment.update(resource="p:1", revision="abc", camera_key="wrist_left")
    action = assignment["action"]
    action.update(stage="spc", operation="print", attempt=1, digest="abc")
    assert w.reserve(action, assignment)["dispatch"]
    w.record(action, {"task_id":"job"})
    w.reconcile(action, dict(resource="p:1", task_id="job", terminal=True))
    ticket = w.begin(s, "manipulation")
    s.latest_observations = (await observe(s)).data["observation"]
    payload = transfer_request(s)
    response = completed_transfer()
    response["research"] = dict(payload["research"], target="physical")
    monkeypatch.setattr("experiments.transfer_mass.capture", lambda *a: [])
    await finish(s, payload, response)
    w.finish(ticket, "completed")
    current = s.run_metadata["manipulation_result"]["session_id"]
    evidence = dict(scope(s), session_id="wrong", detected=True, evidence_path="utm.png", rollout_stopped=True)
    s.run_metadata["utm_verifications"] = dict(scope(s), verification_1=dict(confirmed=True, evidence=evidence))
    with pytest.raises(Busy):
        w.confirm_transfer(s)
    evidence["session_id"] = current
    with pytest.raises(Busy):
        w.confirm_transfer(s)
    assert w.busy("p:1")
    monkeypatch.setattr("experiments.transfer_mass.require", lambda state,root: {"mass_g":12.5})
    w.confirm_transfer(s)
    assert not w.busy("p:1")
    assert w.busy("p:1", "printer_left")
    assert not w.reserve(dict(action, cycle=1, specimen_id="s2"), assignment)["dispatch"]


def test_placement_press_clear_order_and_old_vision_cannot_release(tmp_path):
    from experiments.workcell import Workcell, Busy
    w = Workcell(tmp_path)
    state = sample()
    t = w.begin(state, "manipulation")
    w.finish(t, "completed")
    with pytest.raises(Busy):
        w.begin(sample("second"), "equipment")
    with pytest.raises(Busy):
        w.begin(state, "manipulation")
    w.finish(w.begin(state, "equipment"), "completed")
    state.run_metadata["utm_clear_execution"] = dict(run_id="one", loop_id=1, specimen_id="cube",
        session_id="dispose", state="requested")
    w.finish(w.begin(state,"manipulation"), "completed")
    state.run_metadata["utm_clear_execution"].update(success=True, state="done", replay_execution_verified=True)
    state.run_metadata["utm_verifications"] = dict(run_id="one", loop_id=0, specimen_id="cube",
        verification_2={"confirmed":True, "evidence":dict(session_id="dispose", run_id="one",
            loop_id=1, specimen_id="cube", detected=False, clear_confirmed=True)})
    assert not w.release_verified(state)
    state.run_metadata["utm_verifications"]["loop_id"] = 1
    assert w.release_verified(state)
    assert not w.release_verified(state)
    assert w.begin(sample("second"), "equipment")["operation"] == "measure"


def test_foreign_printer_binding_and_wrong_saved_route_rejected(tmp_path):
    from experiments.workcell import Workcell, Busy
    s = sample()
    s.current_experiment_spec.update(experiment_devices={"robot":"rebot_b601_rs","utm":"press"},
        mtc_task={"task_id":"printer-scale-utm-right", "revision":1})
    s.run_metadata["specimen_result"] = {"device_assignment":dict(station="printer_left",
        action={"run_id":"foreign","specimen_id":"cube","cycle":1})}
    w = Workcell(tmp_path)
    with pytest.raises(Busy):
        w.begin(s,"manipulation")
    s.run_metadata["specimen_result"]["device_assignment"]["action"]["run_id"] = "one"
    with pytest.raises(Busy):
        w.begin(s,"manipulation")
    assert w.begin(sample("another"),"equipment")


def test_held_pickup_cannot_be_reassigned_to_print_job(tmp_path):
    from experiments.workcell import Workcell
    from experiments.resource_claims import ClaimStore
    state = sample()
    action = dict(run_id="one", cycle=1, specimen_id="cube", stage="spc",
                  operation="print", attempt=1, digest="abc")
    binding = dict(resource="printer:one", station="left", printer_profile_id="p", revision=1)
    state.run_metadata["specimen_result"] = dict(device_assignment=dict(binding, action=action))
    w = Workcell(tmp_path)
    w.begin(state, "manipulation")
    store = ClaimStore(tmp_path)
    assert store.busy("printer:one", "left")
    assert not store.reserve(dict(action, run_id="another"), binding)["dispatch"]


def test_virtual_or_unmatched_proof_cannot_release_real_platen(tmp_path):
    from experiments.workcell import Workcell
    state = sample()
    ident = dict(run_id="one", loop_id=1, specimen_id="cube")
    clear = dict(**ident,session_id="clear",state="requested")
    state.run_metadata["utm_clear_execution"] = clear
    w = Workcell(tmp_path)
    w.finish(w.begin(state, "manipulation"), "completed")
    clear.update(state="done", success=True, replay_execution_verified=True)
    proof = dict(**ident,session_id="another",virtualized=False)
    state.run_metadata["utm_verifications"] = dict(**ident,verification_2=dict(confirmed=True,evidence=proof))
    assert not w.release_verified(state)
    proof.update(session_id="clear",virtualized=True)
    assert not w.release_verified(state)


def test_library_exposes_routes_without_activation_or_external_task_details():
    from app import main
    from fastapi.testclient import TestClient
    c = TestClient(main.app, base_url="http://127.0.0.1", client=("127.0.0.1", 8000))
    result = c.get("/api/experiments")
    assert result.is_success
    view = result.json()["context"]["workcell"]
    assert not view["dispatch_allowed"] and "tasks" not in view
    assert view["clearance"]["target"] == "disposal"


@pytest.mark.asyncio
async def test_real_langgraph_equipment_reservation_and_ledger(tmp_path):
    from orchestrator.state import Stage
    from tests.unit.test_utm_clear_cycle import state_with_placement, equipment_data
    from tests.unit.test_runtime_recovery_and_manipulation_status import runtime_fixture, ResultAgent
    from experiments.workcell import Workcell
    state = state_with_placement()
    state.current_experiment_spec.update(experiment_devices={"utm":"press","robot":"omx"})
    data = equipment_data(state)
    data["artifact_execution"] = dict(execution_id="meas-1", manifest_path="artifacts/meas-1/manifest.json")
    runtime, _, _ = runtime_fixture(tmp_path, stage=Stage.EQUIPMENT, agent=ResultAgent("equipment_agent", data))
    runtime._ctx.paths = SimpleNamespace(memory_root=tmp_path / "mem")
    state.stage = Stage.EQUIPMENT
    runtime._state = state
    await runtime.step()
    assert state.stage == Stage.MANIPULATION
    assert "utm_platen" in Workcell(tmp_path / "mem").occupied()
    rows = [json.loads(row) for row in (tmp_path / "workcell.jsonl").read_text().splitlines()]
    assert [row["status"] for row in rows] == ["running", "completed"]
    assert rows[0]["id"] == rows[1]["id"] and rows[1]["specimen_id"] == "s1"
    assert rows[1]["manifest"] == "artifacts/meas-1/manifest.json"
    assert rows[1]["operation"] == "measure"


@pytest.mark.asyncio
async def test_busy_platen_never_calls_agent(tmp_path):
    from orchestrator.state import Stage
    from tests.unit.test_runtime_recovery_and_manipulation_status import runtime_fixture, ResultAgent
    from experiments.workcell import Workcell
    class MustNotRun(ResultAgent):
        async def run(self, state, ctx):
            pytest.fail("busy platen reached hardware boundary")
    Workcell(tmp_path).begin(sample("other"),"equipment")
    runtime, state, events = runtime_fixture(tmp_path, stage=Stage.EQUIPMENT, agent=MustNotRun("equipment_agent", {}))
    state.current_experiment_spec["experiment_devices"] = dict(utm="press")
    runtime._ctx.paths = SimpleNamespace(memory_root=tmp_path)
    await runtime.step()
    assert state.run_metadata["workcell"]["reason"] == "WORKCELL_OCCUPIED"
    assert state.stage != Stage.ANALYSIS


def test_pending_removal_requires_matching_verified_completion(tmp_path):
    from experiments.workcell import Workcell
    from orchestrator.step_receipt import StepReceipt
    state = sample("r")
    ident = dict(run_id="r", loop_id=1, specimen_id="cube")
    clear = state.run_metadata["utm_clear_execution"] = dict(**ident, session_id="drop", state="requested")
    paths = SimpleNamespace(memory_root=tmp_path)
    step = StepReceipt(state, "manipulation", paths, tmp_path)
    step.start()
    step.end("waiting")
    assert "utm_platen" in Workcell(tmp_path).occupied()
    clear.update(session_id="different", success=True, state="done", replay_execution_verified=True)
    evidence = dict(**ident,session_id="different",detected=False,clear_confirmed=True)
    state.run_metadata["utm_verifications"] = dict(**ident,verification_2=dict(confirmed=True,evidence=evidence))
    assert not Workcell(tmp_path).release_verified(state)
    evidence["session_id"] = clear["session_id"] = "drop"
    step = StepReceipt(state, "vision", paths, tmp_path)
    step.start()
    step.end("completed")
    assert not Workcell(tmp_path).occupied()
    assert state.run_metadata["workcell"]["released"] is True


def test_disposal_completion_cannot_target_a_different_session(tmp_path):
    from experiments.workcell import Workcell
    state = sample()
    ident = dict(run_id="one", loop_id=1, specimen_id="cube")
    clear = state.run_metadata["utm_clear_execution"] = dict(**ident,session_id="drop",state="requested")
    w = Workcell(tmp_path)
    w.finish(w.begin(state,"manipulation"),"completed")
    clear.update(session_id="wrong", success=True, state="done", replay_execution_verified=True)
    evidence = dict(**ident, session_id="wrong", detected=False, clear_confirmed=True)
    state.run_metadata["utm_verifications"] = dict(**ident,verification_2=dict(confirmed=True,evidence=evidence))
    assert not w.release_verified(state)


def test_failed_measurement_cannot_release_by_bypassing_clear(tmp_path):
    from experiments.workcell import Workcell, Busy
    w = Workcell(tmp_path)
    s = sample()
    row = w.begin(s, "equipment")
    w.finish(row, "unknown")
    with pytest.raises(Busy):
        w.begin(s, "equipment")
    with pytest.raises(Busy):
        w.begin(sample("next"), "equipment")


def test_full_journal_prefix_pinned_before_display_allowance(tmp_path):
    from app import planning_recovery as r
    path = tmp_path / "events"
    data = b'{"control":1}\n' * 9500
    path.write_bytes(data)
    pin = {"journal_end":r._journal_end(path)}
    assert r.journal_matches(path, pin)
    path.write_bytes(data.replace(b"1", b"0", 1))
    assert not r.journal_matches(path, pin)


def test_specimen_receipt_reads_nested_assignment(tmp_path):
    from orchestrator.step_receipt import StepReceipt
    step = StepReceipt(sample(), "specimen", SimpleNamespace(memory_root=tmp_path), tmp_path)
    step.start()
    step.end("completed", {"specimen_result":{"device_assignment":dict(
        station="left", printer_profile_id="p", revision=1, credential="not-in-log")}})
    last = step.state.run_metadata["workcell"]
    assert (last["station"], last["printer_profile_id"], last["revision"]) == ("left","p",1)
    assert "credential" not in last


@pytest.mark.parametrize("op", ["transfer", "remove"])
def test_restart_does_not_redeliver_waiting_robot_operation(tmp_path, op):
    from experiments.workcell import Workcell, Busy
    state = sample()
    if op == "remove":
        state.run_metadata["utm_clear_execution"] = dict(run_id="one", loop_id=1, specimen_id="cube",
            state="requested", session_id="drop")
    cell = Workcell(tmp_path)
    cell.finish(cell.begin(state, "manipulation"), "waiting")
    with pytest.raises(Busy):
        Workcell(tmp_path).begin(state, "manipulation")


def test_physical_tail_in_test_and_explicit_virtual_do_not_swap(tmp_path):
    from orchestrator.step_receipt import _physical
    from orchestrator.state import Mode
    state = sample()
    state.mode = Mode.TEST
    state.current_experiment_spec = {"specimen_id":"cube"}
    state.run_metadata["specimen_result"] = dict(printer_path="installed_printer", physical_intent=True)
    assert _physical(state, "manipulation")
    state.run_metadata.clear()
    state.current_experiment_spec.update(experiment_devices={"robot":"omx"},
        execution_policy={key:"virtual" for key in ("vision","manipulation","lab_equipment")})
    assert not _physical(state, "equipment")


@pytest.mark.asyncio
@pytest.mark.parametrize("binding", ["pre_execution", "internal_graph", "stage"])
async def test_misplaced_device_agent_never_runs(tmp_path, monkeypatch, binding):
    from tests.unit.test_runtime_recovery_and_manipulation_status import runtime_fixture, ResultAgent
    from orchestrator.state import Stage
    class MustNotRun(ResultAgent):
        async def run(self, state, ctx):
            pytest.fail("wrong stage reached device agent")
    runtime, state, _ = runtime_fixture(tmp_path, stage=Stage.ANALYSIS, agent=ResultAgent("analysis_agent", {}))
    runtime._agent_registry.register(MustNotRun("equipment_agent", {}))
    mod = {binding:[dict(id="foreign", handler="agent.equipment_agent", handler_configured=True)]}
    monkeypatch.setattr(runtime,"_module_runtime_payload",lambda stage:mod)
    if binding == "stage":
        monkeypatch.setattr(runtime, "_agent_name_for_stage", lambda stage:"equipment_agent")
    await runtime.step()
    assert state.stage == Stage.ERROR


def test_only_validated_equipment_entry_can_supersede_unknown(tmp_path, monkeypatch):
    from app import equipment_entry_resume as recovery
    from tests.unit.test_equipment_entry_resume import fixture
    from experiments.workcell import Busy, Workcell
    from orchestrator.step_receipt import StepReceipt
    state, record, program = fixture()
    state.current_experiment_spec["execution_policy"] = {"lab_equipment":"execute"}
    paths = SimpleNamespace(memory_root=tmp_path)
    def attempt():
        return StepReceipt(state, "equipment", paths, tmp_path)
    a = attempt()
    a.start()
    a.end("unknown", {"equipment_workflow_execution_id":"old"})
    req = dict(run_id="run", loop_id=0, specimen_id="spec", requested_by="operator",
               source_execution_id="old", attempt_id="new")
    state.run_metadata["equipment_explicit_restart"] = req
    monkeypatch.setattr(recovery, "inputs", lambda c: (record, program))
    program["sequence"].insert(0, {"action":"click"})
    with pytest.raises(Busy):
        attempt().start()
    program["sequence"].pop(0)
    req["source_execution_id"] = "other"
    with pytest.raises(Busy):
        attempt().start()
    req["source_execution_id"] = "old"
    b = attempt()
    b.start()
    with pytest.raises(Busy):
        attempt().start()
    b.end("unknown", {"equipment_workflow_execution_id":"another"})
    with pytest.raises(Busy):
        attempt().start()
    assert "utm_platen" in Workcell(tmp_path).occupied()


def test_transfer_owner_may_only_recheck_failed_rollout_for_same_session(tmp_path):
    from experiments.workcell import Busy
    from orchestrator.step_receipt import StepReceipt
    from agents.manipulation.startup_retry import _scope
    state = sample()
    paths = SimpleNamespace(memory_root=tmp_path)
    def start():
        s = StepReceipt(state, "manipulation", paths, tmp_path)
        s.start()
        return s
    a = start()
    a.end("waiting", {"manipulation_result":{"session_id":"previous"}})
    retry = state.run_metadata["manipulation_startup_retry"] = dict(
        status="owner_review", session_id="wrong", scope=_scope(state))
    with pytest.raises(Busy):
        start()
    retry["session_id"] = "previous"
    b = start()
    b.end("waiting", {"manipulation_result":{"session_id":"next"}})
    with pytest.raises(Busy):
        start()
