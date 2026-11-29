from copy import deepcopy

import pytest

from agents.core.orchestrator.source_repair import held_operator_question, normalize_source_repair


SCOPE = {
    "request": "온도를 기록하고, 불안정하면 기다려 주세요.",
    "roles": {"entry": "begin", "guard": "review", "success": "finish", "failure": "hold"},
    "owners": {"probe": {"predicates": ["unstable"]}},
}
QUOTE = "온도를 기록"
QUESTION = "측정 온도(°C)를 알려 주시겠어요？"


def mixed():
    return {"kind": "revise", "question": QUESTION,
            "groups": [{"quote": QUOTE, "reason": "측정 조건 명시", "changes": [{"op": "summary", "text": "Measure temperature."}]}],
            "outbound": {"probe": {"quote": "불안정하면", "reason": "안정화 조건 확인", "routes": [
                {"target": "hold", "when": "unstable", "default_route": False, "reason": "Await stable signal."}]}}}


def test_returns_only_the_authored_question_and_preserves_rejected_document():
    doc = mixed()
    previous = deepcopy(doc)
    assert held_operator_question(doc, original_packet=SCOPE) == QUESTION
    assert previous == doc
    with pytest.raises(ValueError):
        normalize_source_repair(doc, original_packet=SCOPE)


@pytest.mark.parametrize("replace", [
    {"kind": "clarify"}, {"kind": "other"}, {"question": None}, {"question": ""},
    {"question": "123?!"}, {"question": "x"*301}, {"question": " ".ljust(5)},
    {"question": "Show\nrun again?"}, {"question": "유니코드\u202e숨김?"}, {"question": chr(96)*3 + "python"},
    {"question": "<script>ok?</script>"}, {"question": "Run $(something)?"}, {"question": "Run system('x')?"},
    {"outbound": {}, "groups": []}, {"outbound": {}, "groups": [{"malformed": True}]},
    {"outbound": {"ghost": {"quote": QUOTE, "reason": "새 단계", "routes": []}}},
    {"outbound": {"probe": {"quote": QUOTE, "reason": "재확인", "routes": [
        {"target":"finish", "when":"unpublished", "default_route":True, "reason":"Hold"}]}}},
    {"groups": [{"quote": "이전 대화에서", "reason": "다른 입력", "changes":[{"op":"summary","text":"no"}]}]},
])
def test_does_not_elevate_an_unusable_question_or_a_separately_invalid_draft(replace):
    assert held_operator_question({**mixed(), **replace}, original_packet=SCOPE) is None


def test_scientific_prose_and_exact_unicode_are_preserved():
    for text in ("Which window (0–10 mm) applies?", "두 γ값 중 어느 쪽인지 알려 주세요", "سؤال؟"):
        assert held_operator_question({**mixed(), "question":text}, original_packet=SCOPE) == text
