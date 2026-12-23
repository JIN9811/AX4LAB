"""Run the chat, research review and cycle dispatcher with isolated virtual stages."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from orchestrator.state import Mode
from tests.unit.test_test_scenario_chat import scenario_controller as scenario_controller
from utils.test_mode_execution_profiles import TestModeExecutionProfileStore as ProfileStore

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("handoff_no_external")]

RESEARCH = ("SEA (J/g) 최대화를 목표로 PLA gyroid 시편 30 mm 큐브, "
            "셀 5–10 mm 벽 두께 0.8–1.6 mm로 해주세요. ")


def save_test_total(controller, saved=20):
    store = ProfileStore(controller._test_mode_execution_profiles_path)
    profile = store.snapshot()
    store.save_profile("virtual_bridge", profile["profiles"]["virtual_bridge"],
                       expected_revision=profile["revision"], total_cycles=saved)
    return store


async def enter_test_review(controller, monkeypatch):
    store = save_test_total(controller)
    original = controller._complete_live_planning_prompt

    async def controlled(*, prompt):
        packet = json.loads(prompt)
        if (packet.get("operation") == "test_scenario_reply"
                and packet["pending_request"]["purpose"] == "provide_inputs"):
            return SimpleNamespace(text=json.dumps({"action": "wait", "fields": [], "message": ""})), "wait"
        return await original(prompt=prompt)

    monkeypatch.setattr(controller, "_complete_live_planning_prompt", controlled)
    start = await controller.planning_message(message="테스트 모드, 가상 브릿지",
                                              session_id=controller._planning_session_id)
    assert start["ok"], start["message"]
    await asyncio.wait_for(controller._test_scenario.task, timeout=45)
    assert controller._planning_pending_request()["purpose"] == "provide_inputs"
    return store


def virtual_stages(c, monkeypatch):
    visits = []
    from orchestrator.langgraph_runtime import ModuleRuntimeContext
    monkeypatch.setattr(ModuleRuntimeContext, "owner_decision_settings", lambda *_: None)

    async def design(*, cycle_index, total_cycles, design_constraints, **kwargs):
        assert design_constraints["printer_test_path"] == "virtual_bridge"
        return {**design_constraints, "specimen_id": f"test-{cycle_index}"}

    async def no_fabrication(*args):
        return {}

    async def tail(spec, *, cycle_index, total_cycles):
        c._state.current_experiment_spec = spec
        visits.append((cycle_index, total_cycles, spec["test_total_cycles"]))
        return {"ok": True, "decision": "continue"}

    monkeypatch.setattr(c, "_run_planning_design_stage", design)
    monkeypatch.setattr(c, "_run_planning_specimen_stage", no_fabrication)
    monkeypatch.setattr("app.rs_startup.before_fabrication", no_fabrication)
    monkeypatch.setattr(c, "_run_planning_loop_tail", tail)
    monkeypatch.setattr(c, "_schedule_post_run_vllm_transition", lambda: None)
    return visits


@pytest.mark.parametrize("mode", [Mode.LIVE, Mode.TEST])
async def test_reviewed_chat_budget_reaches_real_cycle_dispatcher(scenario_controller, monkeypatch, mode):
    c = scenario_controller
    c._state.mode = mode
    visits = virtual_stages(c, monkeypatch)
    store = await enter_test_review(c, monkeypatch)
    proposed = await c.planning_message(
        message=RESEARCH + "총 8개, LHS 4개 이후 BO 4개", session_id=c._planning_session_id)
    assert proposed["ok"], getattr(c._research_dialogue, "last_error", proposed.get("message"))
    review = c._planning_pending_request()
    assert review["purpose"] == "run_review"
    assert review["request"]["review"]["requested_schedule"]["specimens"] == 8
    assert review["request"]["agreed_inputs"]["initial_design_size"] == 4
    assert not visits
    confirmed = await c.planning_message(
        message="네, 시작해 주세요", session_id=c._planning_session_id, expected_pending_id=review["pending_id"])
    assert confirmed["ok"], (confirmed.get("message"), c._planning_messages[-1]["content"])
    metadata = c._state.run_metadata
    assert metadata["orchestrator_design_contract"]["initial_design"]["target"] == 4
    assert len(metadata["orchestrator_design_contract"]["initial_design"]["points"]) == 4
    assert metadata["bo_settings"]["initial_design_size"] == 4
    assert len(visits) == 8
    assert metadata["planning_cycle_contract"]["total_cycles"] == 8
    assert metadata["safety_budget"]["max_loop_count"] == 8
    assert metadata["_planning_resume_context"]["total_cycles"] == 8
    assert visits == [(i, 8, 8) for i in range(1, 9)]
    assert store.snapshot()["total_cycles"] == 20

    if mode == Mode.TEST:
        check_synthetic_lhs_completion(c._state)


def check_synthetic_lhs_completion(state):
    # Exercise BO's real observation filter in Test Mode using only synthetic scores.
    from agents.bo.agent import BOAgent
    state.current_experiment_objective = {"objective_hash": "fixture:test-only-sea"}
    initial = state.run_metadata["orchestrator_design_contract"]["initial_design"]
    for point in initial["points"]:
        request = BOAgent.initial_design_request(state, seed=initial["seed"])
        assert request["phase"] == "initial_design" and request["index"] == point["index"]
        assert request["constraints"] == point["parameters"]
        state.experiment_evaluations.append({
            "evaluation_id": f"sample-{point['index']}",
            "candidate_id": f"sample-{point['index']}",
            "source": "analysis_agent",
            "parameters": point["parameters"],
            "objective_evaluation": {
                "objective_hash": state.current_experiment_objective["objective_hash"],
                "score": float(point["index"]), "feasible": True, "fidelity": "synthetic",
                "provenance_refs": [f"fixture-{point['index']}"],
            },
        })
    assert BOAgent.initial_design_request(state, seed=initial["seed"])["phase"] == "acquisition_ready"


async def test_conflicting_confirmed_test_setup_requires_a_new_review(scenario_controller, monkeypatch):
    from orchestrator import settings_setup

    c = scenario_controller
    visits = virtual_stages(c, monkeypatch)
    await enter_test_review(c, monkeypatch)
    original = settings_setup._admitted

    def admitted(state, group):
        if group == "test_mode":
            return {"target": "test-defaults", "values": {"total_cycles": 12}}
        return original(state, group)

    monkeypatch.setattr(settings_setup, "_admitted", admitted)
    review = await c.planning_message(message=RESEARCH + "총 8개, LHS 4개 이후 BO 4개",
                                      session_id=c._planning_session_id)
    assert review["ok"]
    reply = await c.planning_message(message="네, 시작해 주세요", session_id=c._planning_session_id,
                                     expected_pending_id=c._planning_pending_request()["pending_id"])
    assert not reply["ok"] and reply["failure_code"] == "SETTINGS_PLAN_CONFLICT"
    assert "12" in reply["message"] and "Chat" in reply["message"]
    assert not visits and "planning_cycle_contract" not in c._state.run_metadata


async def test_compound_test_message_cannot_start_an_automatic_device_scenario(scenario_controller, monkeypatch):
    c = scenario_controller

    def forbidden(**kwargs):
        pytest.fail("A planning request is not a device shortcut")

    monkeypatch.setattr(c._test_scenario, "start", forbidden)
    monkeypatch.setattr(c, "_handoff_planning_to_design", forbidden)
    request = "테스트 모드, 실제 출력, " + RESEARCH + "총 8개, LHS 4개 이후 BO 4개"
    result = await c.planning_message(message=request, session_id=c._planning_session_id)
    assert result["ok"]
    assert c._planning_pending_request()["purpose"] == "run_review"
    assert not c._research_dialogue.test_policy
    assert "planning_cycle_contract" not in c._state.run_metadata


@pytest.mark.parametrize("drift", [False, True])
async def test_automatic_input_cannot_replace_saved_budget(scenario_controller, monkeypatch, drift):
    c = scenario_controller
    visits = virtual_stages(c, monkeypatch)
    saved = save_test_total(c).snapshot()["total_cycles"]
    original = c._complete_live_planning_prompt

    async def scripted(*, prompt):
        packet = json.loads(prompt)
        reply, reason = await original(prompt=prompt)
        if (drift and packet.get("operation") == "test_scenario_reply"
                and packet["pending_request"]["purpose"] == "provide_inputs"):
            body = json.loads(reply.text)
            body["message"] += " 총 8개, LHS 4개 이후 BO 4개"
            reply.text = json.dumps(body)
        return reply, reason

    monkeypatch.setattr(c, "_complete_live_planning_prompt", scripted)
    result = await c.planning_message(message="테스트 모드, 가상 브릿지", session_id=c._planning_session_id)
    assert result["ok"]
    await asyncio.wait_for(c._test_scenario.task, timeout=45)
    if drift:
        assert saved != 8
        assert not visits and "planning_cycle_contract" not in c._state.run_metadata
        assert c._planning_pending_request()["purpose"] == "provide_inputs"
        assert c._test_scenario.status == "waiting"
    else:
        assert visits == [(i, saved, saved) for i in range(1, saved + 1)]


async def test_lhs_over_total_keeps_review_open_for_correction(scenario_controller, monkeypatch):
    c = scenario_controller
    visits = virtual_stages(c, monkeypatch)
    await enter_test_review(c, monkeypatch)
    invalid = await c.planning_message(message=RESEARCH + "총 8개, LHS 9개",
                                       session_id=c._planning_session_id)
    assert not invalid["ok"] and "LHS" in invalid["message"]
    assert c._planning_pending_request()["purpose"] == "provide_inputs"
    assert not visits and "planning_cycle_contract" not in c._state.run_metadata
    valid = await c.planning_message(message=RESEARCH + "총 8개, LHS 4개 이후 BO 4개",
                                     session_id=c._planning_session_id)
    assert valid["ok"]
    assert c._planning_pending_request()["purpose"] == "run_review"
