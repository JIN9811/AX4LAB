"""Navigation commands are standalone imperatives, never assent or questions."""
import pytest

from app.control.dialogue import _SAVED_REVIEW


@pytest.mark.parametrize("message", [
    "불러온 실험 계획을 검토해.", "저장된 실험 설정 검토만 해 주세요",
    "불러온 조건 그대로 검토해줘", "저장한 셋업 검토 화면을 열어 줘.",
    "Review the saved plan.", "Please review the loaded experiment setup!",
])
def test_explicit_saved_setup_review(message):
    assert _SAVED_REVIEW.fullmatch(message)


@pytest.mark.parametrize("message", [
    "응", "검토", "불러온 실험 계획을 검토해?", "불러온 실험 계획을 검토하지 마.",
    "불러온 실험 계획을 검토해. 그리고 실행해.", "저장한 조건을 바꿔서 검토해",
    "Review the saved plan?", "Review the saved plan and start", "Don't review the loaded plan.",
])
def test_unrelated_message_not_converted_to_review(message):
    assert not _SAVED_REVIEW.fullmatch(message)
