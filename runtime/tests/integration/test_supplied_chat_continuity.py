"""Repeated requests against a Live planning decision, with all I/O isolated."""
import json
from copy import deepcopy
from unittest.mock import AsyncMock

import pytest

from app.planning_dialogue import dialogue_for
from orchestrator.state import Stage
from tests.integration.test_research_setups import lab as lab
from tests.unit.test_chat_printer_route import register
from tests.unit.test_planning_dialogue import response

FIRST = ("왼쪽 425번 미출력 하강, 기존 시편 1개 압축시험, 50×50×50 mm. "
         "UTM 압축 속도 50 mm/min, 하중 범위 2,000 kgf, 종료 변위 35 mm.")
REPEAT = ("현재 검토한 왼쪽 425번 미출력 하강부터 기존 실험 루프대로 1회만 실행해. "
          "작업셀 확인 기록은 그대로 적용해. 베드 위 다른 물체는 시험 시편이 아니며 빈 베드 확인은 등록되지 않았어.")
GOAL = dict(field="goal", value="기존 시편 1개 압축시험", source_quote="기존 시편 1개 압축시험")
SIZE = dict(field="specimen_size_mm", value=[50]*3, source_quote="50×50×50 mm")


@pytest.fixture
def chat(lab, monkeypatch):
    c = lab.owner
    d = dialogue_for(c)
    register(d, monkeypatch)
    handoff = AsyncMock()
    monkeypatch.setattr(c, "_handoff_planning_to_design", handoff)
    packets = []

    def send(text, intent="plan_active_workflow", *, updates=(), action="review", reply=True):
        old = deepcopy(d.pending)
        pending_id = old["pending_id"] if old and reply else None

        async def classify(*args, **kwargs):
            return dict(intent=intent, pending_id=pending_id if intent == "confirm_pending" else None)

        async def model(*, prompt):
            packet = json.loads(prompt)
            packets.append(packet)
            choice = action if action in packet["allowed_actions"] else "review"
            return response(choice, "실험 계획을 검토했습니다.", list(updates)), "ok"

        monkeypatch.setattr("app.control.dialogue.classify_chat_request", classify)
        monkeypatch.setattr(c, "_complete_live_planning_prompt", model)
        body = dict(message=text, session_id=c._planning_session_id)
        if pending_id:
            body["expected_pending_id"] = pending_id
        result = lab.client.post("/api/planning/message", json=body)
        assert result.status_code == 200, result.text[:240]
        assert packets[-1]["message"] == text
        assert c._state.stage == Stage.IDLE and not c._planning_handoff_active()
        handoff.assert_not_called()
        return packets[-1], result.json()

    return c, d, send


@pytest.mark.parametrize(("intent", "message"), [
    ("plan_active_workflow", REPEAT),
    ("start_run", "왼쪽 425번 미출력 하강부터 그대로 진행해"),
    ("start_run", "현재 검토한 계획대로 실행해."),
    ("plan_active_workflow", "Continue the existing specimen test on printer 425."),
])
def test_same_review_retains_inputs_and_decision(chat, intent, message):
    c, d, send = chat
    _, result = send(FIRST, updates=(GOAL, SIZE))
    assert result["ok"], getattr(d, "last_error", result["message"])
    old = deepcopy(d.pending)
    inputs = old["request"]["agreed_inputs"]
    assert inputs["requested_trial"] == dict(speed_mm_min=50, load_range_kgf=2000, end_displacement_mm=35)
    assert inputs["requested_printer"]["station"] == "printer_left"
    version = c._setup_store().revision()
    packet, result = send(message, intent)
    assert packet["agreed_inputs"] == inputs
    assert packet["admission_status"]["missing_inputs"] == []
    assert {"collect", "execute"}.isdisjoint(packet["allowed_actions"])
    assert result["ok"], getattr(d, "last_error", result["message"])
    assert d.pending == old and c._setup_store().revision() == version
    assert not getattr(c, "_workcell_review", None)


def test_incomplete_review_keeps_the_size_when_the_source_is_repeated(chat):
    _, d, send = chat
    send("425번 미출력 하강 50×50×50 mm", updates=(SIZE,), action="collect")
    assert d.pending["purpose"] == "provide_inputs"
    packet, result = send("미출력 하강, 기존 시편 1개 압축시험", updates=(GOAL,), reply=False)
    assert packet["admission_status"]["missing_inputs"] == ["goal"]
    assert result["ok"] and d.pending["purpose"] == "run_review"
    assert d.pending["request"]["agreed_inputs"]["specimen_size_mm"] == [50] * 3


@pytest.mark.parametrize(("message", "key", "change"), [
    ("450번 미출력 하강으로 변경", "requested_printer", {"station": "printer_right"}),
    ("미출력 하강 유지. 압축 속도 30 mm/min", "requested_trial", {"speed_mm_min": 30}),
    ("기존 시편 40×40×40 mm로 변경", "specimen_size_mm", [40]*3),
])
def test_change_only_replaces_edited_values_and_reissues_review(chat, message, key, change):
    _, d, send = chat
    send(FIRST, updates=(GOAL, SIZE))
    old = deepcopy(d.pending)
    edits = [dict(field=key, value=change, source_quote="40×40×40 mm")] if key == "specimen_size_mm" else []
    _, result = send(message, updates=edits)
    assert result["ok"], getattr(d, "last_error", result["message"])
    assert d.pending["pending_id"] != old["pending_id"]
    current = deepcopy(d.pending["request"]["agreed_inputs"])
    changed = current.pop(key)
    original = old["request"]["agreed_inputs"]
    prior = original.pop(key)
    assert current == original
    if key == "requested_printer":
        assert changed["station"] == change["station"]
    elif key == "requested_trial":
        assert changed == {**prior, **change}
    else:
        assert changed == change


@pytest.mark.parametrize(("message", "reply"), [
    ("새 실험으로 기존 시편 미출력 하강", True),
    ("Plan another experiment using an existing specimen.", True),
    ("425번 미출력 하강부터", False),
])
def test_new_or_unbound_request_does_not_inherit_supplied_conditions(chat, message, reply):
    _, d, send = chat
    send(FIRST, updates=(GOAL, SIZE))
    old = d.pending["pending_id"]
    packet, result = send(message, action="collect", reply=reply)
    assert packet["agreed_inputs"] == {"existing_specimen": True}
    assert result["ok"] and d.pending["pending_id"] != old
    assert "requested_trial" not in d.pending["request"]["agreed_inputs"]


def test_manufacturing_is_not_a_supplied_reply(chat):
    _, _, send = chat
    send(FIRST, updates=(GOAL, SIZE))
    packet, _ = send("미출력 하강 말고 Gyroid를 새로 출력해", action="collect")
    assert "existing_specimen" not in packet["agreed_inputs"]
    assert "material" in packet["input_contract"]


def test_repeat_cannot_create_execution_authority(chat, monkeypatch):
    from app import workcell_review
    c, d, send = chat
    send(FIRST, updates=(GOAL, SIZE))
    old = deepcopy(d.pending)
    review = AsyncMock(side_effect=ValueError("Missing workcell review"))
    monkeypatch.setattr(workcell_review, "for_execution", review)
    send(REPEAT)
    review.assert_not_awaited()
    _, result = send("이 계획으로 시작해", "confirm_pending", action="execute")
    assert not result["ok"] and "Missing workcell review" in result["message"]
    assert d.pending == old
    review.assert_awaited_once()
    assert not getattr(c, "_workcell_review", None)


@pytest.mark.parametrize(("intent", "purpose", "message", "expected"), [
    ("confirm_pending", "run_review", "이대로 425번 미출력 하강부터 실행해", "confirm_pending"),
    ("confirm_pending", "run_review", "미출력 하강으로 새 실험을 계획해", "plan_active_workflow"),
    ("confirm_pending", "run_review", "425번 미출력 하강 조건이 뭐야?", "planning_question"),
    ("confirm_pending", "provide_inputs", "425번 미출력 하강부터 진행", "plan_active_workflow"),
    ("start_run", "run_review", "미출력 하강부터 이어서", "plan_active_workflow"),
    ("plan_active_workflow", "run_review", "미출력 하강부터 이어서", "plan_active_workflow"),
])
async def test_matching_source_does_not_override_a_bound_reply(intent, purpose, message, expected):
    from agents.core.orchestrator.decision import classify_chat_request
    from tests.unit.test_orchestrator_decision import Model, state

    pending = dict(kind="conversation", purpose=purpose, pending_id="live",
                   request=dict(agreed_inputs=dict(existing_specimen=True),
                                review=dict(settings=dict(existing_specimen=True))))
    provider = Model(dict(intent=intent, pending_id="live" if intent == "confirm_pending" else None, reason="reply"))
    decision = await classify_chat_request(state(), provider, message=message, pending_id="live",
        context=dict(route_design=True, planning_questions=True, request={"pending_request": pending}))
    assert decision["intent"] == expected
    assert decision["pending_id"] == ("live" if expected == "confirm_pending" else None)
