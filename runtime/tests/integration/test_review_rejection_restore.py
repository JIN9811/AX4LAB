"""A failed Chat turn is visible history and never a queued command."""
import json
from copy import deepcopy
from hashlib import sha256
from unittest.mock import AsyncMock
import pytest

from app import planning_recovery as pr, workcell_review as wc
from tests.integration.test_research_setups import lab as lab
from tests.integration.test_supplied_chat_continuity import chat as chat, FIRST, GOAL, SIZE


def test_rejection_preserves_ready_review_without_replaying_execution(lab, chat, monkeypatch):
    owner, dialog, send = chat
    send(FIRST, updates=(GOAL, SIZE))
    pending = deepcopy(dialog.pending)
    refused = AsyncMock(side_effect=ValueError("Missing workcell review"))
    monkeypatch.setattr(wc, "for_execution", refused)
    _, result = send("현재 검토한 계획대로 실행해.", "confirm_pending", action="execute")
    assert not result["ok"] and refused.await_count == 1
    previous = owner._planning_transcript_path().read_bytes()
    fresh = lab.boot()
    fresh._handoff_planning_to_design = AsyncMock()
    fresh.restore_live_research(None)
    assert fresh._planning_pending_request() == pending
    assert fresh._planning_transcript_path().read_bytes() == previous
    assert fresh._planning_message_total == owner._planning_message_total
    assert fresh._planning_messages[-1]["ok"] is False
    assert not getattr(fresh, "_workcell_review", None)
    fresh._handoff_planning_to_design.assert_not_called()
    assert refused.await_count == 1
    assert pr.start_turn(fresh._research_dialogue)


@pytest.mark.parametrize("change", ["truncated", "positive", "incomplete", "edited", "extra", "order", "other", "valid"])
def test_only_completed_negative_dialogue_may_follow_the_saved_turn(tmp_path, change):
    def line(item):
        return (json.dumps(item)+"\n").encode()
    operator = dict(role="operator", content="go", conversation_input=True, transcript_index=0)
    reply = dict(role="orchestrator", content="review", ok=True, transcript_index=1)
    reviewed = line(operator) + line(reply)
    record = dict(status="ready", pending=dict(kind="conversation",purpose="run_review"),
                  transcript_bytes=len(reviewed), turn_bytes=len(reviewed),
                  turn_sha256=sha256(reviewed).hexdigest(), message_total=2)
    first = dict(operator, transcript_index=2)
    second = dict(reply, ok=False, content="blocked", transcript_index=3)
    if change=="positive": second["ok"]=True
    if change=="extra": second["updates"]={"goal":"another"}
    if change=="order": first["transcript_index"]=4
    if change=="other": first["conversation_input"]=False
    if change=="edited": reviewed=reviewed.replace(b"review",b"change")
    data = reviewed + line(first) + (b"" if change=="incomplete" else line(second))
    if change=="truncated": data=data[:-1]
    path=tmp_path/"transcript.jsonl"
    path.write_bytes(data)
    if change=="valid":
        assert pr._recent_transcript(path,record,8)[-1]==second
    else:
        with pytest.raises(pr.ResearchRecoveryConflict):
            pr._recent_transcript(path,record,8)
