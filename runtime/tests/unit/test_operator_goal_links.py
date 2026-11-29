import json

import pytest

from agents.core.orchestrator.operator_revision import OperatorRevision, operator_revision_request
from backends.llm_backend import LLMResponse
from orchestrator.approval_binding import fingerprint
from tests.unit.test_operator_revision import example


QUESTION = "How many fresh specimens per condition?"
ANSWER = "조건마다 새 시편 세 개로 하고, 두 파장을 비교해 줘."
EDITS = [{"op": "protocol", "field": "replicates", "value": 3}, {"op": "protocol", "field": "comparison", "value": "Compare two wavelengths."}]
GOALS = [{"quote": "새 시편 세 개", "changes": [0], "reason": "각 조건의 독립 반복 측정"},
         {"quote": "두 파장을 비교", "changes": [1], "reason": "파장에 따른 차이 검토"}]


def invoke(*, answer=ANSWER, changes=None, goals=None, source_kind="proposal", source_text=None, question=None,
           raw_goals=True, untrusted_source=False):
    inputs, plan = example()
    if source_kind == "clarification":
        inputs["planning_brief"] = {"clarifications": [{"question": QUESTION, "answer": answer}]}
    anchor = {"kind": source_kind, "text": source_text or (QUESTION if source_kind == "clarification" else plan.summary)}
    fields = {"kind": "clarify" if question else "revise", "changes": (changes if changes is not None else EDITS)}
    if raw_goals:
        fields["goals"] = goals if goals is not None else GOALS
    if question:
        fields["question"] = question
    fixed = "a" * 64
    packet, schema = operator_revision_request(answer, inputs, plan, fixed, [], answer_to=anchor)
    if untrusted_source:
        packet["answer_to"] = {"kind":"proposal", "text":"Other agent's scope"}
    llm = LLMResponse(model="recorded", text=json.dumps(fields, ensure_ascii=False), raw={"choices": [
        {"message": {}, "finish_reason": "stop"}], "ax4lab_delivery": {"provider":"vllm","model":"recorded",
        "endpoint":"offline","response_id":"goal-fixture"}})
    result = OperatorRevision.from_reply(packet, llm, previous=plan, inputs=inputs, parent_digest=fixed, answer_to=anchor)
    return result, packet, schema.schema


def test_second_domain_optics_links_two_authored_edits_to_exact_answer_spans():
    result, packet, schema = invoke()
    assert packet["answer_to"] == {"kind":"proposal", "text": example()[1].summary}
    assert packet["goal_link_version"] == 1 and packet["request"] == ANSWER
    assert packet["previous"]["protocol"]["question"] == "Signal stability?"
    assert result.candidate.protocol.replicates == 3 and result.candidate.protocol.comparison == "Compare two wavelengths."
    assert result.answer_to == packet["answer_to"] and result.answer_digest == fingerprint(ANSWER)
    assert "goals" in schema["required"]
    assert [{k:v for k,v in g.items() if k not in ("start","end")} for g in result.goals] == GOALS
    assert [ANSWER[g["start"]:g["end"]] for g in result.goals] == [g["quote"] for g in GOALS]
    assert result.provider_json_digest == fingerprint({"kind":"revise", "changes":EDITS,"goals":GOALS})


def test_a_real_question_is_not_replaced_by_a_prior_summary_or_generic_prompt():
    result, packet, _ = invoke(source_kind="clarification")
    assert result.answer_to == {"kind":"clarification", "text":QUESTION}
    assert packet["planning_brief"]["clarifications"][-1] == {"question":QUESTION, "answer":ANSWER}
    with pytest.raises(ValueError):
        invoke(source_kind="clarification", source_text="Another question?")
    with pytest.raises(ValueError):
        invoke(source_kind="proposal", source_text="Invented proposal.")
    with pytest.raises(ValueError):
        invoke(untrusted_source=True)


def test_ambiguous_request_asks_for_a_measurement_without_model_context_changes():
    result, _, _ = invoke(answer="조금 부드럽게 하고 싶어요.", changes=[], goals=[],
                          question="설계 하중에서의 정적 강성을 줄일까요, 동적 진동을 줄일까요?")
    assert result.candidate.kind == "clarify" and result.candidate.steps == [] and result.goals == []
    assert result.candidate.graph_edit is None and result.candidate.summary.endswith("?")


@pytest.mark.parametrize("goals", [
    [], [{"quote":"new specimens", "changes":[0,1], "reason":"from the previous model reply"}],
    [{"quote":"새 시편 세 개", "changes":[0,2], "reason":"index outside reply"}],
    [{"quote":"새 시편 세 개", "changes":[0], "reason":"second operation not explained"}],
    [{"quote":"새 시편 세 개", "changes":[0,0,1], "reason":"duplicate index"}],
    [{"quote":" ", "changes":[0,1], "reason":"trivial repeated separator"}],
])
def test_missing_foreign_or_ambiguous_attribution_is_rejected(goals):
    with pytest.raises(ValueError):
        invoke(goals=goals)


def test_all_new_receipts_require_the_model_to_supply_goal_links():
    with pytest.raises(ValueError):
        invoke(raw_goals=False)
    with pytest.raises(ValueError):
        invoke(answer="반복 또는 반복", goals=[{"quote":"반복","changes":[0,1],"reason":"not a unique source span"}])
