"""Confirming a reviewed single specimen never re-enters copied model values."""
from copy import deepcopy
from unittest.mock import AsyncMock

import pytest

from app import workcell_review
from tests.integration.test_research_setups import lab as lab
from tests.integration.test_supplied_chat_continuity import chat as chat, FIRST, GOAL, SIZE

EXECUTE = "현재 검토한 왼쪽 425번 미출력 하강 계획대로 1런 실행해."
SHORT = "현재 검토한 계획대로 실행해."


def row(field, value, quote):
    return dict(field=field, value=value, source_quote=quote)


@pytest.fixture
def reviewed(chat, monkeypatch):
    c, d, send = chat
    _, result = send(FIRST, updates=(GOAL, SIZE))
    assert result["ok"]
    check = AsyncMock(side_effect=ValueError("Workcell review required"))
    monkeypatch.setattr(workcell_review, "for_execution", check)
    return c, d, send, check


@pytest.mark.parametrize("echo", ["copied", "count", "short"])
def test_confirmation_reaches_workcell_once_with_original_review(reviewed, echo):
    c, d, send, check = reviewed
    old = deepcopy(d.pending)
    revision = c._setup_store().revision()
    inputs = old["request"]["agreed_inputs"]
    copied = [GOAL, SIZE, row("requested_printer", inputs["requested_printer"], "425번"),
              row("requested_trial", inputs["requested_trial"], "현재 검토한")]
    updates = [row("specimen_count", 1, "1런")] if echo == "count" else copied
    packet, result = send(SHORT if echo == "short" else EXECUTE, "confirm_pending",
                          updates=updates, action="execute")
    assert packet["agreed_inputs"] == inputs and "execute" in packet["allowed_actions"]
    assert not result["ok"] and result["message"] == "Workcell review required"
    check.assert_awaited_once()
    assert check.await_args.args[1] == old
    assert d.pending == old and c._setup_store().revision() == revision


@pytest.mark.parametrize("message,update", [
    (EXECUTE.replace("425", "450"), GOAL),
    (EXECUTE.replace("1런", "2런"), GOAL),
    (EXECUTE.replace("왼쪽", "오른쪽"), GOAL),
    (EXECUTE.replace("계획대로", "계획대로 압축 속도 30 mm/min으로"), GOAL),
    (EXECUTE.replace("계획대로", "계획대로 40×40×40 mm로"), SIZE),
    (EXECUTE.replace("실행해.", "실행해도 돼?"), GOAL),
    (EXECUTE, row("specimen_count", True, "1런")),
    (EXECUTE, row("goal", "새 조건", "현재 검토한")),
])
def test_changed_conditions_cannot_hide_behind_model_copy(reviewed, message, update):
    _, d, send, check = reviewed
    old = deepcopy(d.pending)
    _, result = send(message, "confirm_pending", updates=[update], action="execute")
    assert not result["ok"] and d.pending == old
    check.assert_not_awaited()


def test_unrecognized_update_has_public_reason_without_model_data(reviewed):
    _, d, send, check = reviewed
    old = deepcopy(d.pending)
    update = row("internal_provider_blob", "SECRET_991", "1런")
    _, result = send(EXECUTE, "confirm_pending", updates=[update], action="execute")
    assert not result["ok"] and result["reason_code"] == "dialogue_inputs"
    assert "[dialogue_inputs]" in result["message"]
    assert "SECRET_991" not in str(result) and "internal_provider_blob" not in str(result)
    assert d.pending == old
    check.assert_not_awaited()


def test_motion_unavailable_is_not_a_changed_plan(reviewed):
    c, d, send, check = reviewed
    pending = deepcopy(d.pending)
    check.side_effect = workcell_review.PrinterMotionUnavailable("untrusted detail")
    _, result = send(EXECUTE, "confirm_pending", updates=[], action="execute")
    assert not result["ok"] and result["error_type"] == "PrinterMotionUnavailable"
    assert result["reason_code"] == "BAMBU_X2D_HOMING_PATH_UNVERIFIED"
    assert "G28" in result["message"] and "untrusted detail" not in result["message"]
    assert d.pending == pending
    c._handoff_planning_to_design.assert_not_awaited()
