"""A model may finish classifying a message in the stage after submission."""

import pytest
from tests.unit.test_planning_setup_api import controller as controller, model
from tests.unit.test_scoped_followup import active as active, Inbox
from orchestrator.state import Stage

MESSAGE = "다음 검토에서는 25 mm 종료 구간과 전체 최대 하중을 구분해서 알려줘"


@pytest.mark.parametrize("where", ["classifying", "publishing"])
async def test_same_specimen_advice_follows_the_live_stage(active, monkeypatch, where):
    c = active

    def progress():
        c._state.stage = Stage.SPECIMEN

    if where == "publishing":
        original = c.emit_runtime_event

        async def emit(**event):
            if event["event_type"] == "user_reply":
                progress()
            return await original(**event)

        monkeypatch.setattr(c, "emit_runtime_event", emit)
    model(c, "runtime_note", mutate=progress if where == "classifying" else None)
    reply = await c.planning_message(
        message=MESSAGE,
        session_id=c._planning_session_id,
        constraints={
            "live_stage": "design",
            "live_run_id": c._state.run_id,
            "live_specimen_id": "plate-1",
        },
    )
    assert reply["ok"] and reply["status"] == "queued", reply.get("message")
    rows = await Inbox(c._state)._drain_operator_followups(stage=Stage.SPECIMEN, phase="pre_stage")
    assert len(rows) == 1 and rows[0]["followup_id"] == reply["followup_id"]
    assert rows[0]["stage_at_submit"] == "specimen" and rows[0]["delivery"] == "note"
    assert rows[0]["orchestrator_action"] is None
    assert c._state.stage is Stage.SPECIMEN and not c._state.is_paused


@pytest.mark.parametrize(
    "changed",
    [
        {"experiment_id": "new-experiment"},
        {"loop_count": 1},
        {"is_paused": True},
        {"stop_requested": True},
        {"stage": Stage.COMPLETE},
        {"stage": Stage.ERROR},
        {"current_experiment_spec": {"specimen_id": "plate-2"}},
    ],
)
async def test_note_never_rolls_into_a_different_decision_or_reopens_execution(active, changed):
    c = active

    def progress():
        for key, value in changed.items():
            setattr(c._state, key, value)

    model(c, "runtime_note", mutate=progress)
    reply = await c.planning_message(message=MESSAGE, session_id=c._planning_session_id)
    assert not reply["ok"] and not c._state.run_metadata.get("operator_followup_queue")
    assert all(getattr(c._state, k) == v for k, v in changed.items())


async def test_new_pending_review_cannot_receive_an_in_flight_advisory(active):
    c = active
    model(
        c,
        "runtime_note",
        mutate=lambda: c._state.run_metadata.update(orchestrator_pending_handoff="new"),
    )
    reply = await c.planning_message(message=MESSAGE, session_id=c._planning_session_id)
    m = c._state.run_metadata
    assert not reply["ok"] and not m.get("operator_followup_queue")
    assert m["orchestrator_pending_handoff"] == "new"
