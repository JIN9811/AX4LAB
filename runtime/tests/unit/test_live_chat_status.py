from copy import deepcopy
import pytest
from orchestrator.state import Stage
from tests.unit.test_planning_setup_api import controller as controller, model
from tests.unit.test_scoped_followup import active as active, enqueue, Inbox


async def ask(c, msg, **kwargs):
    return await c.planning_message(message=msg, session_id=c._planning_session_id, **kwargs)


async def test_active_status_is_an_exact_scoped_readback_not_another_llm_guess(active):
    c = active
    c._state.stage = Stage.ANALYSIS
    c._state.loop_count = 3
    m = c._state.run_metadata
    m["planning_cycle_contract"] = dict(schema="planning_cycle_contract.v1", total_cycles=8)
    await enqueue(c, message="Private earlier note")
    model(c, "question")
    before = deepcopy(m["operator_followup_queue"])
    reply = await ask(c, "현재 상태가 어때? 장비를 조작하지 말고 설명해 줘.")
    text = reply["message"]
    assert reply.get("ok") and reply.get("status") == "runtime_status"
    assert "분석" in text and "3/8" in text and "plate-1" in text
    assert "전달 대기 1건" in text and "Private" not in text
    assert c._state.run_metadata["operator_followup_queue"] == before
    assert c._planning_messages[-1]["content"] == text
    await Inbox(c._state)._drain_operator_followups(stage=Stage.ANALYSIS, phase="pre_stage")
    delivered = await ask(c, "지금 어디까지 진행됐어?")
    assert "전달 완료 1건" in delivered["message"]
    assert not c._state.run_metadata["operator_followup_queue"]
    assert not c._state.stop_requested


async def test_runtime_question_can_inspect_a_hold_without_confirming_it(active):
    c = active
    c._state.run_metadata.update(orchestrator_pending_handoff="held")
    c._state.is_paused = True
    model(c, "question")
    reply = await ask(c, "지금 실험 진행 상황 알려줘", expected_pending_id="held")
    assert reply.get("ok") and "일시정지" in reply["message"] and "검토 대기" in reply["message"]
    assert c._state.run_metadata["orchestrator_pending_handoff"] == "held" and c._state.is_paused
    assert not c._state.run_metadata.get("operator_followup_queue")
    stale = await ask(c, "지금 상태가 어때?", expected_pending_id="other-hold")
    assert not stale["ok"]


async def test_live_progress_requested_across_an_ordinary_stage_boundary(active):
    c = active
    model(c, "question", mutate=lambda: setattr(c._state, "stage", Stage.VISION))
    reply = await ask(c, "What is the current run status?")
    assert reply["ok"] and "Vision" in reply["message"] and "/" not in reply["message"]
    assert "plate-1" in reply["message"]


@pytest.mark.parametrize(
    "question",
    [
        "Why does the printer report an error status?",
        "상태 모니터링이 되면 출력 시간 제한이 필요해?",
        "현재 실험 계획의 UTM 속도를 알려줘",
        "어제 실험 진행 상황을 분석해 줘",
        "카메라 상태 알려줘",
        "시편 설계는 몇 종류야?",
        "현재 목표와 지표를 설명해 줘",
        "What is the current total load?",
        "상태가 양호하면 계속해",
        "지금 다음 단계로 가자",
    ],
)
def test_science_device_and_command_messages_are_not_status_shortcuts(question):
    from app.planning_live_status import progress_question

    assert not progress_question(question)


@pytest.mark.parametrize("ordinal,accepted", [(3, 0), (1, 2)])
async def test_parallel_status_counts_accepted_specimens(active, ordinal, accepted):
    c = active
    c._state.loop_count = ordinal - 1
    c._state.current_experiment_spec = {"specimen_id": f"part-{ordinal}"}
    c._record_cycle_budget(4, mode="live", source="planning_runtime")
    c._state.run_metadata["specimen_pipeline"] = {"limit": 4, "completed": accepted}
    model(c, "question")
    reply = await ask(c, "현재 상태가 어때?")
    assert reply["status"] == "runtime_status"
    assert f"완료 {accepted}/4회" in reply["message"] and f"part-{ordinal}" in reply["message"]


@pytest.mark.parametrize("cycle,planned", [(2, False), (4, False), (4, True)])
async def test_virtual_status_after_guardian_returns_to_live(controller, monkeypatch, cycle, planned):
    from types import SimpleNamespace
    from orchestrator.state import Mode

    c = controller
    c._bind_planning_session(None)
    c._state.mode = Mode.LIVE
    c._record_cycle_budget(4, mode="test", source="planning_runtime")

    def loop(*, on_event, **kwargs):
        async def step():
            assert c._state.mode == Mode.TEST
            c._state.loop_count = cycle
            row = {"decision": "stop", "termination_kind": "cycle_budget" if planned else "device_health"}
            await on_event({"type": "node.completed", "payload": {"node_id": "guardian", "status": "done",
                            "result": {"guardian": row}}})
            c._state.stage = Stage.COMPLETE
        return SimpleNamespace(step=step)

    monkeypatch.setattr(c, "_new_execution_run_loop", loop)
    spec = {"specimen_id": "virtual", "test_mode_autofill": True, "printer_test_path": "virtual_bridge"}
    tail = await c._run_planning_loop_tail(spec, cycle_index=cycle, total_cycles=4, resume_stage=Stage.GUARDIAN)
    assert tail["planned_final_stop"] is planned
    assert c._state.mode == Mode.LIVE and c._state.stage == Stage.COMPLETE
    model(c, "question")
    message = (await ask(c, "What is the current run status?"))["message"]
    assert message.startswith("TEST · ") and f"Cycles completed {cycle}/4" in message
    assert ("Complete" in message) is planned
    assert ("Stopped" in message) is not planned
