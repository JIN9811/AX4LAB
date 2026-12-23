"""Saved setup navigation stays in the existing review path, with external I/O disabled."""
from copy import deepcopy
from unittest.mock import AsyncMock

import pytest

from app import planning_printer, workcell_review
from app.planning_dialogue import dialogue_for
from orchestrator.state import Stage
from tests.integration.test_research_setups import PLAN, SUPPLIED, lab as lab, load, save
from tests.unit.test_chat_printer_route import register
from tests.unit.test_planning_dialogue import response


REVIEW = "불러온 실험 계획을 검토해."


def send(lab, monkeypatch, values, *, message=REVIEW, bound=True, action="answer", updates=None,
         intent="planning_question", changed=False):
    c = lab.owner
    row = save(lab, values)
    assert load(lab.client, row).status_code == 200
    d = dialogue_for(c)
    old = deepcopy(d.pending)
    assert old["purpose"] == "provide_inputs"
    if changed:
        d.pending["request"]["agreed_inputs"]["goal"] = "다른 실험"
        old = deepcopy(d.pending)
    revision = c._setup_store().revision()

    async def classify(*args, **kwargs):
        return {"intent": intent, "pending_id": None}

    async def model(**kwargs):
        return response(action, "불러온 실험 계획을 검토하겠습니다.", updates), "ok"

    handoff, execution = AsyncMock(), AsyncMock()
    monkeypatch.setattr("app.control.dialogue.classify_chat_request", classify)
    monkeypatch.setattr(c, "_complete_live_planning_prompt", model)
    monkeypatch.setattr(c, "_handoff_planning_to_design", handoff)
    monkeypatch.setattr(workcell_review, "for_execution", execution)
    body = dict(message=message, session_id=c._planning_session_id)
    if bound:
        body["expected_pending_id"] = old["pending_id"]
    result = lab.client.post("/api/planning/message", json=body)
    assert result.status_code == 200, result.text[:200]
    handoff.assert_not_called()
    execution.assert_not_called()
    assert c._state.stage == Stage.IDLE and not c._planning_handoff_active() and c._run_task is None
    assert not c._state.run_metadata.get("runtime_approvals")
    assert c._setup_store().revision() == revision and d.values() == values
    return result.json(), old, d.pending


@pytest.mark.parametrize("bound", [True, False])
def test_loaded_425_answer_opens_review_only(lab, monkeypatch, bound):
    register(dialogue_for(lab.owner), monkeypatch)
    values = {**SUPPLIED, **planning_printer.spoken(lab.owner, "425번 프린터"),
              "requested_trial": {"speed_mm_min": 50, "load_range_kgf": 2000, "end_displacement_mm": 35}}
    result, old, pending = send(lab, monkeypatch, values, bound=bound)
    assert result["ok"] and pending["purpose"] == "run_review"
    assert pending["pending_id"] != old["pending_id"]
    assert pending["request"]["saved_setup_id"] == old["request"]["saved_setup_id"]
    assert pending["request"]["agreed_inputs"] == values
    assert pending["request"]["review"]["requested_printer"]["station"] == "printer_left"
    assert pending["request"]["review"]["requested_trial"] == values["requested_trial"]
    restored = lab.boot()
    restored.restore_live_research(None)
    assert restored._planning_pending_request() == pending


def test_loaded_manufacturing_plan_opens_review_without_edits(lab, monkeypatch):
    result, old, pending = send(lab, monkeypatch, PLAN, message="Review the saved plan.", intent="change_setup")
    assert result["ok"] and pending["purpose"] == "run_review"
    assert pending["request"]["agreed_inputs"] == PLAN
    assert pending["request"]["saved_setup_id"] == old["request"]["saved_setup_id"]


@pytest.mark.parametrize("values,options", [
    ({"existing_specimen": True, "goal": "압축시험"}, {}),
    (SUPPLIED, {"changed": True}),
    (SUPPLIED, {"message": "검토할까?"}),
    (SUPPLIED, {"message": "불러온 실험 계획을 검토해?"}),
    (SUPPLIED, {"message": "불러온 실험 계획을 검토하지 마."}),
    (SUPPLIED, {"message": "네", "intent": "unclear"}),
    (SUPPLIED, {"action": "execute"}),
    (SUPPLIED, {"action": "review", "updates": [{"field": "goal", "value": "실험 계획", "source_quote": "실험 계획"}]}),
])
def test_saved_setup_review_never_guesses_or_changes_values(lab, monkeypatch, values, options):
    _, old, pending = send(lab, monkeypatch, values, **options)
    assert pending == old


def test_repeated_loaded_review_is_not_execution_consent(lab, monkeypatch):
    _, _, review = send(lab, monkeypatch, SUPPLIED)
    c = lab.owner
    old = deepcopy(review)
    assert old["purpose"] == "run_review"

    async def classify(*args, **kwargs):
        return {"intent": "confirm_pending", "pending_id": old["pending_id"]}

    monkeypatch.setattr("app.control.dialogue.classify_chat_request", classify)
    result = lab.client.post("/api/planning/message", json={"message": REVIEW,
        "session_id": c._planning_session_id, "expected_pending_id": old["pending_id"]})
    assert result.status_code == 200 and result.json()["ok"]
    assert c._planning_pending_request() == old
    assert c._state.stage == Stage.IDLE and not c._planning_handoff_active()
    workcell_review.for_execution.assert_not_called()
