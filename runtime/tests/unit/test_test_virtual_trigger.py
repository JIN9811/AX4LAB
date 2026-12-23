"""A human's first virtual command goes through real planning_message and review."""
import asyncio
import json

import pytest

from orchestrator.state import Mode
from tests.unit.test_test_chat_budget import save_test_total, virtual_stages
from tests.unit.test_test_scenario_chat import scenario_controller as scenario_controller

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("handoff_no_external")]

VIRTUAL = "테스트 모드, 가상 브릿지, "
COUNT = "총 8개, LHS 4개 이후 BO 4개"
SHAPE = "PLA gyroid 시편 35 mm 큐브, 셀 6–9 mm 벽 두께 0.9–1.3 mm"


def scripted_turns(c, monkeypatch, *, drift="", stale=False, bad_source=None):
    original = c._complete_live_planning_prompt
    reviews = []
    saw_shape = False

    async def controlled(*, prompt):
        nonlocal saw_shape
        packet = json.loads(prompt)
        reply, reason = await original(prompt=prompt)
        if packet.get("operation") == "research_conversation":
            body = json.loads(reply.text)
            # This extractor only accepts the first human message on its own.
            if packet["message"].startswith(VIRTUAL):
                saw_shape = SHAPE in packet["message"]
                body.update(action="collect", answer="목표를 알려 주세요.", updates=[])
                if saw_shape:
                    body["updates"] = [{"field":key, "value":value, "source_quote":quote}
                        for key, value, quote in (
                            ("geometry_type", "gyroid", "gyroid"), ("material", "PLA", "PLA"),
                            ("specimen_size_mm", [30 if bad_source == "wrong_value" else 35] * 3,
                             "30 mm" if bad_source == "wrong_quote" else "35 mm"),
                            ("cell_size_bounds_mm", [6.,9.], "6–9 mm"),
                            ("wall_thickness_bounds_mm", [.9,1.3], "0.9–1.3 mm"))]
                    if bad_source == "omitted":
                        body["updates"] = []
                    if bad_source == "shadowed":
                        body["updates"].append({"field":"specimen_size_mm",
                            "value":[30,30,30], "source_quote":"35 mm"})
            elif saw_shape and not stale:
                body["updates"] = [row for row in body["updates"] if row["field"] == "goal"]
            reply.text = json.dumps(body)
        if packet.get("operation") == "test_scenario_reply":
            pending = packet["pending_request"]
            if pending["purpose"] == "run_review":
                reviews.append(pending["request"])
            if pending["purpose"] == "provide_inputs":
                body = json.loads(reply.text)
                if saw_shape and not stale:
                    assert packet["available_scenario_inputs"]["specimen_size_mm"] == [35, 35, 35]
                    body["message"] = "SEA (J/g) 최대화"
                body["message"] += " " + drift
                reply.text = json.dumps(body)
        return reply, reason

    monkeypatch.setattr(c, "_complete_live_planning_prompt", controlled)
    return reviews


async def trigger(c, message):
    result = await c.planning_message(message=message, session_id=c._planning_session_id)
    assert result["ok"], result.get("message")
    assert c._test_scenario.task, (c._test_scenario.status, (c._planning_pending_request() or {}).get("purpose"))
    await asyncio.wait_for(c._test_scenario.task, timeout=60)


@pytest.mark.parametrize("shape", ["", SHAPE])
async def test_one_human_message_carries_budget_to_automatic_review(scenario_controller, monkeypatch, shape):
    c = scenario_controller
    c._state.mode = Mode.TEST
    saved = save_test_total(c)
    visits = virtual_stages(c, monkeypatch)
    reviews = scripted_turns(c, monkeypatch)
    message = VIRTUAL + COUNT + (", " + shape if shape else "")
    await trigger(c, message)
    assert len(reviews) == 1, (c._test_scenario.status, getattr(c._research_dialogue, "last_error", None))
    assert c._test_scenario.status == "complete"
    human = [m["content"] for m in c._planning_messages if m["role"] == "operator" and m.get("input_source") != "test_scenario"]
    assert human == [message]
    assert not any(message in m["content"] for m in c._planning_messages if m.get("input_source") == "test_scenario")
    assert c._test_scenario.constraints["test_total_cycles"] == 8
    assert c._test_scenario.constraints["initial_design_size"] == 4
    assert c._test_scenario.constraints["printer_test_path"] == "virtual_bridge"
    metadata = c._state.run_metadata
    admitted = metadata["orchestrator_planning_boundary"]["constraints"]
    assert admitted["specimen_count"] == admitted["test_total_cycles"] == 8
    assert admitted["initial_design_size"] == 4
    assert reviews[0]["review"]["requested_schedule"] == {"specimens": 8}
    agreed = reviews[0]["agreed_inputs"]
    assert agreed["initial_design_size"] == 4
    if shape:
        assert agreed["geometry_type"] == "gyroid"
        assert agreed["specimen_size_mm"] == [35, 35, 35]
        assert agreed["cell_size_bounds_mm"] == [6., 9.]
        assert agreed["wall_thickness_bounds_mm"] == [.9, 1.3]
        for key in ("geometry_type", "specimen_size_mm", "cell_size_bounds_mm", "wall_thickness_bounds_mm"):
            assert admitted[key] == agreed[key]
        space = metadata["orchestrator_design_contract"]["parameter_space"]
        assert space["cell_size_mm"] == [6., 9.]
        assert space["wall_thickness_mm"] == [.9, 1.3]
    assert visits == [(i, 8, 8) for i in range(1, 9)]
    assert c._state.run_metadata["planning_cycle_contract"]["total_cycles"] == 8
    assert c._state.run_metadata["bo_settings"]["initial_design_size"] == 4
    assert saved.snapshot()["total_cycles"] == 20


@pytest.mark.parametrize("drift", ["총 12개", "LHS 6개", "LHS 4개 이후 BO 5개"])
async def test_generated_reply_cannot_overrule_first_human_command(scenario_controller, monkeypatch, drift):
    c = scenario_controller
    c._state.mode = Mode.TEST
    save_test_total(c)
    visits = virtual_stages(c, monkeypatch)
    reviews = scripted_turns(c, monkeypatch, drift=drift)
    await trigger(c, VIRTUAL + COUNT)
    assert not visits and not reviews
    assert c._test_scenario.status == "waiting"
    assert c._planning_pending_request()["purpose"] == "provide_inputs"
    assert "planning_cycle_contract" not in c._state.run_metadata


@pytest.mark.parametrize("mode", ["saved_device", "incoming_policy"])
async def test_scheduled_virtual_request_never_authorizes_hardware(scenario_controller, monkeypatch, mode):
    c = scenario_controller
    store = save_test_total(c)
    fields = {}
    if mode == "saved_device":
        profile = store.snapshot()
        selected = profile["profiles"]["virtual_bridge"]
        selected["agents"]["lab_equipment"]["device_mode"] = "real"
        store.save_profile("virtual_bridge", selected, expected_revision=profile["revision"])
    else:
        fields = {"execution_policy": {"vision": "execute"}}

    def forbidden(**kwargs):
        pytest.fail("A compound virtual request cannot start with physical settings")

    monkeypatch.setattr(c._test_scenario, "start", forbidden)
    monkeypatch.setattr(c, "_handoff_planning_to_design", forbidden)
    reply = await c.planning_message(message=VIRTUAL + COUNT, session_id=c._planning_session_id, constraints=fields)
    assert not reply["ok"] and "virtual" in reply["message"]
    assert "planning_cycle_contract" not in c._state.run_metadata


@pytest.mark.parametrize("message", [
    "테스트 모드, 실제 출력, " + COUNT,
    "테스트 모드, 설치 프린터, " + COUNT,
    VIRTUAL + COUNT + ", 실제 출력",
    VIRTUAL + COUNT + " 예시",
    VIRTUAL + COUNT + " 가능한가요?",
    VIRTUAL + COUNT + " 실행하지 마",
    VIRTUAL + "총 8개, LHS 4개 이후 BO 6개",
    VIRTUAL + "총 8개, LHS 9개",
])
async def test_only_explicit_consistent_virtual_schedules_can_start(scenario_controller, monkeypatch, message):
    c = scenario_controller
    def forbidden(**kwargs):
        pytest.fail("A non-scenario message must not authorize execution")
    monkeypatch.setattr(c._test_scenario, "start", forbidden)
    monkeypatch.setattr(c, "_handoff_planning_to_design", forbidden)
    await c.planning_message(message=message, session_id=c._planning_session_id)
    assert "planning_cycle_contract" not in c._state.run_metadata


async def test_stale_generated_dimensions_cannot_reach_approval(scenario_controller, monkeypatch):
    c = scenario_controller
    c._state.mode = Mode.TEST
    visits = virtual_stages(c, monkeypatch)
    reviews = scripted_turns(c, monkeypatch, stale=True)
    await trigger(c, VIRTUAL + COUNT + ", " + SHAPE)
    assert not visits and not reviews and c._test_scenario.status == "waiting"
    held = c._planning_pending_request()
    assert held["purpose"] == "provide_inputs"
    assert held["request"]["agreed_inputs"]["specimen_size_mm"] == [35, 35, 35]
    assert "planning_cycle_contract" not in c._state.run_metadata


@pytest.mark.parametrize("bad_source", ["wrong_quote", "wrong_value", "omitted", "shadowed"])
async def test_automatic_quote_cannot_be_attributed_to_human(scenario_controller, monkeypatch, bad_source):
    c = scenario_controller
    c._state.mode = Mode.TEST
    visits = virtual_stages(c, monkeypatch)
    scripted_turns(c, monkeypatch, bad_source=bad_source, stale=True)
    result = await c.planning_message(message=VIRTUAL + COUNT + ", " + SHAPE, session_id=c._planning_session_id)
    assert not result["ok"]
    assert c._test_scenario.task is None
    assert not visits


@pytest.mark.parametrize("change", ["stop", "session", "revision"])
async def test_command_cannot_start_after_scope_changes_during_reply(scenario_controller, monkeypatch, change):
    c = scenario_controller
    c._state.mode = Mode.TEST
    scripted_turns(c, monkeypatch)
    original = c.emit_runtime_event
    changed = []
    starts = []

    async def interrupt(*args, **event):
        result = await original(*args, **event)
        if event.get("event_type") == "planning_setup_changed" and not changed:
            changed.append(True)
            if change == "session":
                c._planning_session_id += "-reset"
            elif change == "stop":
                c._state.stop_requested = True
            else:
                c._test_input_revision += 1
        return result

    def record_start(**kwargs):
        starts.append(kwargs)
        return True

    monkeypatch.setattr(c, "emit_runtime_event", interrupt)
    monkeypatch.setattr(c._test_scenario, "start", record_start)
    result = await c.planning_message(message=VIRTUAL + COUNT, session_id=c._planning_session_id)
    assert changed
    assert not result["ok"] and not starts


async def test_failed_second_design_cannot_complete_the_automatic_scenario(scenario_controller, monkeypatch):
    c = scenario_controller
    c._state.mode = Mode.TEST
    save_test_total(c)
    visits = virtual_stages(c, monkeypatch)
    scripted_turns(c, monkeypatch)
    original = c._run_planning_design_stage

    async def design(*, cycle_index, **kwargs):
        if cycle_index == 2:
            raise ValueError("controlled second design failure")
        return await original(cycle_index=cycle_index, **kwargs)

    monkeypatch.setattr(c, "_run_planning_design_stage", design)
    await trigger(c, VIRTUAL + "총 3개, LHS 2개 이후 BO 1개")
    assert visits == [(1, 3, 3)]
    assert not c._planning_handoff_active() and not c._planning_pending_request()
    assert c._test_scenario.admission_task.result()["ok"] is False
    assert any(m.get("role") == "design_ai" and m.get("ok") is False
               and "controlled second design failure" in m.get("content", "") for m in c._planning_messages)
    assert c._test_scenario.status == "failed"


@pytest.mark.parametrize(("result", "expected"), [
    ({"ok": True}, "complete"),
    ({"ok": False}, "failed"),
    ({"ok": False, "status": "deferred"}, "waiting"),
    ({"ok": True, "status": "awaiting_approval"}, "waiting"),
    ({"ok": False, "status": "blocked"}, "waiting"),
    ({"ok": True, "pending": True}, "waiting"),
    ({"ok": True, "decision": "pending_guardian_review"}, "waiting"),
    ({"ok": True, "decision": "pending_operator_approval"}, "waiting"),
    ({"ok": True, "decision": "pending_vision_verification"}, "waiting"),
    ({"ok": True, "decision": "waiting_printer"}, "waiting"),
    ({"ok": True, "decision": "paused_before_equipment"}, "waiting"),
    ({"ok": True, "decision": "complete"}, "complete"),
    ({"ok": True, "decision": "preflight_complete"}, "complete"),
    ({"ok": True, "decision": "continue"}, "complete"),
    ({"ok": True, "decision": "stop", "planned_final_stop": True}, "complete"),
    ({"ok": True, "decision": "stop"}, "stopped"),
    ({"ok": False, "decision": "stop"}, "failed"),
    ({"ok": True, "decision": "error"}, "failed"),
    (None, "failed"),
    ("cancelled", "stopped"),
])
async def test_automatic_handoff_result_is_session_scoped(result, expected):
    from types import SimpleNamespace
    from app.test_scenario import TestScenarioInput

    state = SimpleNamespace(run_id="own", stop_requested=False, safe_stop_requested=False,
                            emergency_stop_requested=False)
    controller = SimpleNamespace(_state=state, _test_input_revision=1, _planning_session_id="session",
                                 _planning_request_lock=asyncio.Lock(), _planning_handoff_task=None,
                                 _planning_handoff_active=lambda: False, _run_task=None,
                                 _planning_pending_request=lambda: None)
    driver = TestScenarioInput(controller)
    assert driver.start(goal="test", constraints={}, operator_inputs={"material": "PLA"})
    task = asyncio.get_running_loop().create_future()
    driver.track_admission(task)
    if result == "cancelled":
        task.cancel()
    else:
        task.set_result(result)
    await driver.task
    assert driver.status == expected

    # A completed task from an earlier session must never decide a later one.
    controller._planning_session_id = "next"
    assert driver.start(goal="test", constraints={}, operator_inputs={"material": "PLA"})
    await driver.task
    assert driver.status == "complete" and driver.admission_task is None


@pytest.mark.parametrize(("suffix", "choice", "expected"), [
    ("", True, True), ("", False, False), ("", None, None),
    (", 경계 정리 사용", None, True), (", boundary cleanup off", None, False),
])
async def test_cleanup_follows_only_operator_choice_through_automatic_review(
        scenario_controller, monkeypatch, suffix, choice, expected):
    c = scenario_controller
    c._state.mode = Mode.TEST
    save_test_total(c, saved=3)
    visits = virtual_stages(c, monkeypatch)
    scripted_turns(c, monkeypatch)
    observed = []
    original = c._run_planning_design_stage

    async def design(*, design_constraints, **kwargs):
        observed.append(design_constraints.get("boundary_cleanup"))
        return await original(design_constraints=design_constraints, **kwargs)

    monkeypatch.setattr(c, "_run_planning_design_stage", design)
    constraints = {} if choice is None else {"boundary_cleanup": choice}
    result = await c.planning_message(message=VIRTUAL + "총 3개, LHS 2개 이후 BO 1개" + suffix,
                                      constraints=constraints, session_id=c._planning_session_id)
    assert result["ok"], result.get("message")
    await asyncio.wait_for(c._test_scenario.task, timeout=60)
    assert len(visits) == 3
    admitted = c._state.run_metadata["orchestrator_planning_boundary"]["constraints"]
    assert admitted.get("boundary_cleanup") is expected
    assert observed == [expected] * 3


@pytest.mark.parametrize("value", ["true", 1, None, False])
async def test_conflicting_or_invalid_cleanup_stops_before_automatic_input(scenario_controller, value):
    c = scenario_controller
    c._state.mode = Mode.TEST
    result = await c.planning_message(
        message=VIRTUAL + "총 3개, LHS 2개 이후 BO 1개, 경계 정리 사용",
        constraints={"boundary_cleanup": value}, session_id=c._planning_session_id)
    assert not result["ok"] and "boundary_cleanup" in result["message"]
    assert c._test_scenario.task is None


@pytest.mark.parametrize("suffix", [
    "총 10개, LHS 4개, BO 4개, 경계 정리 사용",
    "총 시편 수는 10개, LHS 4개 이후 BO 4개, 경계 정리 해제",
    "총 10개, LHS 4개 이후 BO 4, 경계 정리 사용",
    COUNT + ", 12개로 변경, 경계 정리 해제",
    COUNT + ", 실행하지 말아줘, 경계 정리 사용",
    COUNT + ", 계획만 세워줘, 경계 정리 해제",
    COUNT + ", 실행하지 않음, 경계 정리 사용",
])
async def test_virtual_command_never_auto_approves_unresolved_counts_or_holds(scenario_controller, monkeypatch, suffix):
    c = scenario_controller
    c._state.mode = Mode.TEST
    scripted_turns(c, monkeypatch)

    def forbidden(**kwargs):
        pytest.fail("Ambiguous or negated virtual command reached automatic approval")

    monkeypatch.setattr(c._test_scenario, "start", forbidden)
    monkeypatch.setattr(c, "_handoff_planning_to_design", forbidden)
    await c.planning_message(message=VIRTUAL + suffix, session_id=c._planning_session_id)
    assert "planning_cycle_contract" not in c._state.run_metadata


async def test_automatic_scenario_preserves_held_guardian_decision(scenario_controller, monkeypatch):
    from orchestrator.langgraph_runtime import LangGraphRunLoop
    from orchestrator.state import AgentRuntimeStatus, Stage

    c = scenario_controller
    c._state.mode = Mode.TEST
    save_test_total(c)
    run_tail = c._run_planning_loop_tail
    visits = virtual_stages(c, monkeypatch)
    scripted_turns(c, monkeypatch)
    virtual_tail = c._run_planning_loop_tail

    async def recover(loop):
        assert loop._state.stage == Stage.GUARDIAN
        await loop._pause_for_guardian_recovery(
            stage=Stage.GUARDIAN, status=AgentRuntimeStatus(),
            result_data={"guardian": {"decision": "continue", "action": "recover",
                                      "reason": "EQUIPMENT_WORKFLOW_REVIEW_REQUIRED"}})

    async def tail(spec, *, cycle_index, total_cycles):
        result = await virtual_tail(spec, cycle_index=cycle_index, total_cycles=total_cycles)
        if cycle_index == 2:
            c._state.loop_count = 1
            return await run_tail(spec, cycle_index=cycle_index, total_cycles=total_cycles,
                                  resume_stage=Stage.GUARDIAN)
        return result

    monkeypatch.setattr(LangGraphRunLoop, "step", recover)
    monkeypatch.setattr(c, "_run_planning_loop_tail", tail)
    await trigger(c, VIRTUAL + "총 3개, LHS 2개 이후 BO 1개")
    assert visits == [(1, 3, 3), (2, 3, 3)]
    assert c._state.stage == Stage.GUARDIAN and c._state.is_paused and c._state.loop_count == 1
    assert c._state.run_metadata["guardian_recovery_wait"]["status"] == "waiting"
    assert not c._planning_handoff_active() and not c._planning_pending_request()
    response = c._test_scenario.admission_task.result()
    assert response["ok"] is True and response["message"] == "EQUIPMENT_WORKFLOW_REVIEW_REQUIRED"
    assert c._test_scenario.status == "waiting"
    assert response["decision"] == "pending_guardian_review"


@pytest.mark.parametrize("message", ["테스트 모드, 가상 브릿지", VIRTUAL + COUNT])
@pytest.mark.parametrize("paused", [True, False])
async def test_new_test_preserves_interrupted_design(scenario_controller, monkeypatch, message, paused):
    from copy import deepcopy
    from orchestrator.state import Stage

    c = scenario_controller
    state = c._state
    state.stage = Stage.DESIGN
    state.is_paused = paused
    state.loop_count = 2
    state.current_experiment_spec = {"specimen_id": "saved-design"}
    c._store_planning_resume_context(goal="saved", current_spec=state.current_experiment_spec,
        design_constraints={}, cycle_index=3, total_cycles=5, phase="specimen")
    before = deepcopy(state.run_metadata["_planning_resume_context"])

    def no_start(**kwargs):
        pytest.fail("New request overwrote a recoverable run")

    monkeypatch.setattr(c._test_scenario, "start", no_start)
    response = await c.planning_message(message=message, session_id=c._planning_session_id)
    assert not response["ok"] and response["status"] == "blocked"
    assert not any(m.get("content") == message for m in c._planning_messages)
    assert not c._planning_pending_request()
    preset = await c._run_test_mode_planning(goal=None, constraints={}, operator_message=message)
    assert preset.get("failure_code") == "RUN_RECOVERY_PENDING"
    direct = await c._handoff_planning_to_design(goal="new", constraints={"test_mode_autofill": True})
    assert not direct["ok"] and direct["status"] == "blocked"
    assert state is c._state and state.is_paused is paused and state.loop_count == 2
    assert state.run_metadata["_planning_resume_context"] == before
    assert "orchestrator_planning_boundary" not in state.run_metadata


async def test_virtual_test_after_complete_gets_new_execution_identity(scenario_controller, monkeypatch):
    from orchestrator.state import Stage

    c = scenario_controller
    old = c._state
    old.stage = Stage.COMPLETE
    old.loop_count = 4
    old.current_experiment_spec = {"specimen_id": "old-specimen"}
    old.run_metadata.update(specimen_pipeline={"completed": 4}, equipment_result={"old": True},
                            test_mode_profile={"profile_id": "physical_print", "total_cycles": 4},
                            execution_policy={"printer": "execute"},
                            orchestrator_planning_boundary={"key": "old-review", "status": "consumed"})
    c._record_cycle_budget(4, mode="test", source="planning_runtime")
    c._run_workcell = ("old-review", {"schedule": {"limit": 4}})
    resets = []
    reset = c._reset_planning_workflow_controls

    def record_reset():
        resets.append(c._state.run_id)
        reset()

    monkeypatch.setattr(c, "_reset_planning_workflow_controls", record_reset)
    save_test_total(c)
    visits = virtual_stages(c, monkeypatch)
    scripted_turns(c, monkeypatch)
    await trigger(c, VIRTUAL + COUNT)
    assert c._test_scenario.status == "complete"
    assert c._state.run_id != old.run_id and c._state.experiment_id != old.experiment_id
    # A second reset after Design would clear a stop that arrived during setup.
    assert resets == [old.run_id]
    assert c._state.loop_count == 0
    metadata = c._state.run_metadata
    assert not metadata.get("specimen_pipeline") and not metadata.get("equipment_result")
    assert metadata.get("test_mode_profile", {}).get("total_cycles") != 4
    assert metadata.get("execution_policy", {}).get("printer") != "execute"
    boundary = metadata["orchestrator_planning_boundary"]
    assert not boundary["previous_spec"] and c._run_workcell[0] == boundary["key"]
    assert metadata["planning_cycle_contract"]["total_cycles"] == 8
    assert len(visits) == 8


@pytest.mark.parametrize("data", [b"", b"{", b"\xff", b"{}"])
@pytest.mark.parametrize("message", ["테스트 모드", "테스트 모드, 실제 출력", VIRTUAL + COUNT])
async def test_bad_profile_never_starts_autofill(scenario_controller, monkeypatch, data, message):
    c = scenario_controller
    path = c._test_mode_execution_profiles_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    monkeypatch.setattr(c._test_scenario, "start", lambda **kwargs: pytest.fail("Started with invalid profile"))
    reply = await c.planning_message(message=message, session_id=c._planning_session_id)
    assert not reply["ok"] and reply["failure_code"] == "PROFILE_STORE_INVALID"
    assert path.read_bytes() == data
    assert not c._planning_pending_request()
    assert "planning_cycle_contract" not in c._state.run_metadata


async def test_inline_test_reads_count_and_policy_from_one_revision(scenario_controller, monkeypatch):
    from utils.test_mode_execution_profiles import TestModeExecutionProfileStore as Store

    c = scenario_controller
    original = Store.snapshot
    reads = []
    def once(store):
        reads.append(store.path)
        return original(store)

    captured = {}
    monkeypatch.setattr(Store, "snapshot", once)
    monkeypatch.setattr(c._test_scenario, "start", lambda **kw: captured.update(kw) or True)
    reply = await c._run_test_mode_planning(goal=None, constraints={}, operator_message="테스트 모드, 가상 브릿지")
    assert reply["ok"] and reads == [c._test_mode_execution_profiles_path]
    spec = captured["constraints"]
    assert spec["test_total_cycles"] == spec["test_mode_profile"]["total_cycles"] == 15


async def test_damaged_profile_during_pending_printer_choice_preserves_the_hold(scenario_controller):
    c = scenario_controller
    c._state.current_experiment_spec = {"specimen_id": "pending"}
    c._state.run_metadata["pending_specimen_input"] = {"type": "printer_test_path_choice"}
    path = c._test_mode_execution_profiles_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")
    reply = await c._handle_pending_specimen_operator_input(message="실제 출력", session_id=c._planning_session_id)
    assert not reply["ok"] and reply["failure_code"] == "PROFILE_STORE_INVALID"
    assert c._state.run_metadata["pending_specimen_input"]["type"] == "printer_test_path_choice"
    assert c._state.current_experiment_spec == {"specimen_id": "pending"}
