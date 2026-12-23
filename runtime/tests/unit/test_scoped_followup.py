"""A Live note belongs to one experiment. It is never a device or settings approval."""

from copy import deepcopy
from types import SimpleNamespace
import pytest

from tests.unit.test_planning_setup_api import controller as controller, model
from orchestrator.stage_events import StageEvents
from orchestrator.state import OrchestratorState, Stage


@pytest.fixture
def active(controller):
    c = controller
    c._bind_planning_session(None)
    c._planning_setup_projection()
    c._state.stage = Stage.DESIGN
    c._state.active_goal = "Measure absorbed energy"
    c._state.current_experiment_spec = {"specimen_id": "plate-1"}
    c._run_task = SimpleNamespace(done=lambda: False)
    yield c
    c._run_task = None


def live_envelope(c, queued=True):
    return {
        "live_run_id": c._state.run_id,
        "live_loop_id": c._state.loop_count,
        "live_specimen_id": c._state.current_experiment_spec["specimen_id"],
        "live_is_running": True,
        "live_runtime_followup_queue_only": queued,
        "live_followup_source": "live_gui_busy_chat" if queued else "live_gui_run_chat",
        "live_pending_id": (c._planning_pending_request() or {}).get("pending_id", ""),
    }


def automatic_chat(c):
    cancelled = []
    c._test_scenario.trigger_message = "initial scenario"
    c._test_scenario.task = SimpleNamespace(done=lambda: False, cancel=lambda: cancelled.append(True))
    return cancelled


@pytest.mark.parametrize("queued", [True, False])
@pytest.mark.parametrize("change", ["finished", "finishing", "next_run", "held", "new_pending", "session"])
async def test_late_running_tab_cannot_become_a_plan_or_take_over_chat(active, monkeypatch, change, queued):
    c = active
    cancelled = automatic_chat(c)
    metadata = c._state.run_metadata
    if change == "new_pending":
        metadata["orchestrator_pending_handoff"] = "held-before"
    tab, sid = live_envelope(c, queued), c._planning_session_id
    if change in {"finished", "finishing"}:
        c._state.stage = Stage.COMPLETE
        if change == "finished":
            c._run_task = None
    elif change == "session":
        sid = "old-session"
    elif change == "next_run":
        tab["live_run_id"] = "superseded"
    else:
        metadata["orchestrator_pending_handoff"] = "held-after"
    invoked = []
    monkeypatch.setattr(c, "_apply_inference_backend", lambda *a: invoked.append(a))
    model(c, "question")
    before = c._planning_message_total
    result = await c.planning_message(message="안녕", session_id=sid, constraints=tab)
    assert not result["ok"] and not invoked and not cancelled
    assert c._planning_message_total == before and not metadata.get("operator_followup_queue")


@pytest.mark.parametrize("queued", [True, False])
async def test_current_advice_preserves_automatic_input_and_is_applied_once(active, queued):
    c = active
    cancelled = automatic_chat(c)
    model(c, "runtime_note")
    result = await c.planning_message(message="Report the 25 mm interval.", session_id=c._planning_session_id,
                                      constraints=live_envelope(c, queued))
    assert result["ok"] and result["status"] == "queued" and not cancelled
    inbox = Inbox(c._state)
    first = await inbox._drain_operator_followups(stage=Stage.ANALYSIS, phase="pre_stage")
    assert [r["followup_id"] for r in first] == [result["followup_id"]]
    assert not await inbox._drain_operator_followups(stage=Stage.ANALYSIS, phase="pre_stage")


async def test_legacy_queue_only_does_not_fall_through_to_idle_conversation(active):
    c = active
    c._run_task = None
    c._state.stage = Stage.IDLE
    result = await c.planning_message(message="hello", constraints={"live_runtime_followup_queue_only": True})
    assert not result["ok"]


@pytest.mark.parametrize("cmd", ["stop", "긴급정지"])
async def test_exact_stop_commands_still_take_precedence_over_stale_tabs(active, monkeypatch, cmd):
    async def stopped(**kwargs):
        return {"ok": True, "stopped": True}
    monkeypatch.setattr(active, "stop" if cmd == "stop" else "emergency_stop", stopped)
    result = await active.planning_message(message=cmd, session_id="previous",
                                            constraints=dict(live_envelope(active), live_run_id="old"))
    assert result == {"ok": True, "stopped": True}


class Inbox(StageEvents):
    def __init__(self, state):
        self._state = state
        self.log = []

    async def _emit(self, **event):
        self.log.append(event)

    async def _record_orchestrator_followup(self, **row):
        self.log.append(row)


async def enqueue(c, message="Report the 25 mm range", **constraints):
    return await c._queue_runtime_operator_followup_message(
        message=message,
        goal=None,
        constraints=constraints,
        session_id=c._planning_session_id,
        intake_scope=c._planning_intake_scope(),
    )


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("live_run_id", "previous"),
        ("live_experiment_id", "old-experiment"),
        ("live_loop_id", 35),
        ("live_specimen_id", "plate-2"),
        ("live_mode", "replay"),
    ],
)
async def test_previous_tab_cannot_offer_a_reply_to_any_other_review(active, key, value):
    c = active
    m = c._state.run_metadata
    m["orchestrator_pending_handoff"] = "current"
    model(c, "confirm_pending")
    request = await c.planning_message(
        message="Continue the current review",
        session_id=c._planning_session_id,
        constraints={key: value, "live_runtime_followup_queue_only": True},
    )
    assert not request["ok"] and not m.get("operator_followup_queue")
    assert m["orchestrator_pending_handoff"] == "current" and not m.get(
        "orchestrator_review_revision"
    )


async def test_no_silent_drop_or_forged_context_and_restored_messages_consumed_once(active):
    c = active
    meta = c._state.run_metadata
    assert (await enqueue(c, live_active_goal="fake", live_stage="fake", live_is_running=False))[
        "ok"
    ]
    row = meta["operator_followup_queue"][0]
    assert row["run_context"]["active_goal"] == c._state.active_goal
    assert row["run_context"]["stage"] == "design" and row["run_context"]["is_running"]
    assert row["specimen_id"] == "plate-1"
    meta["operator_followup_queue"] += [
        deepcopy(row),
        dict(row, run_id="other", followup_id="wrong-run"),
        dict(row, loop_id=2, followup_id="wrong-loop"),
        dict(row, specimen_id="plate-3", followup_id="wrong-specimen"),
        dict(row, experiment_id="other", followup_id="wrong-experiment"),
        dict(row, status="consumed"),
        dict(
            row,
            run_context=dict(row["run_context"], run_id="previous"),
            followup_id="wrong-context",
        ),
    ]
    restored = OrchestratorState.model_validate_json(c._state.model_dump_json())
    box = Inbox(restored)
    rows = await box._drain_operator_followups(stage=Stage.DESIGN, phase="pre_stage")
    m = restored.run_metadata
    assert [x["followup_id"] for x in rows] == [row["followup_id"]]
    assert m["orchestrator_review_revision"] == 1 and m["operator_followup_queue"] == []
    assert [x["followup_id"] for x in m["operator_followup_context"]] == [row["followup_id"]]
    assert len([e for e in box.log if e.get("event_type") == "operator.followup_consumed"]) == 1
    assert len([e for e in box.log if e.get("event_type") == "operator.followup_expired"]) == 5
    m["operator_followup_queue"] = [row]
    assert await box._drain_operator_followups(stage=Stage.DESIGN, phase="pre_stage") == []
    assert m["orchestrator_review_revision"] == 1 and not m["operator_followup_queue"]


async def test_notes_accepted_only_for_active_execution_and_do_not_confirm_a_checkpoint(active):
    c = active
    model(c, "runtime_note")
    old = deepcopy(c._state.current_experiment_spec)
    result = await c.planning_message(
        message="다음 분석에 25 mm 구간을 표시해 줘",
        session_id=c._planning_session_id,
        constraints=dict(
            live_run_id=c._state.run_id, orchestrator_action={"action": "refresh_observation"}
        ),
    )
    assert result["ok"] and result.get("status") == "queued"
    m = c._state.run_metadata
    record = m["operator_followup_queue"][0]
    assert record["orchestrator_action"] is None and record["delivery"] == "note"
    assert record["followup_id"] == result["followup_id"]
    rows = await Inbox(c._state)._drain_operator_followups(stage=Stage.ANALYSIS, phase="pre_stage")
    assert len(rows) == 1 and m["operator_followup_context"][-1]["message"].startswith("다음 분석")
    assert not m.get("runtime_approvals") and c._state.current_experiment_spec == old


async def test_full_inbox_preserves_unconsumed_records(active):
    c = active
    queue = [{"followup_id": str(i), "message": str(i), "status": "queued"} for i in range(50)]
    c._state.run_metadata["operator_followup_queue"] = deepcopy(queue)
    result = await enqueue(c, message="51")
    assert not result["ok"]
    assert c._state.run_metadata["operator_followup_queue"] == queue


async def test_stale_checkpoint_reply_expires_without_resuming_another_checkpoint(active):
    c = active
    meta = c._state.run_metadata
    meta["orchestrator_pending_handoff"] = "held-1"
    assert (await enqueue(c))["ok"]
    meta["orchestrator_pending_handoff"] = "held-2"
    assert (
        await Inbox(c._state)._drain_operator_followups(stage=Stage.DESIGN, phase="pre_stage") == []
    )
    assert not meta.get("orchestrator_review_revision")
    assert not meta.get("operator_followup_context") and not meta["operator_followup_queue"]
    assert meta["orchestrator_pending_handoff"] == "held-2"

@pytest.mark.parametrize("marker", ["orchestrator_pending_handoff", "orchestrator_waiting_entry"])
async def test_automatic_input_sees_only_a_held_review_not_work_in_progress(active, monkeypatch, marker):
    """Review may take minutes. A completed owner's result is not a question."""
    import asyncio
    import json
    from orchestrator.orchestrator_checkpoint import handoff_checkpoint
    from orchestrator.operator_followups import checkpoint

    c = active
    m, key = c._state.run_metadata, "run:design:result"
    private = "raw-owner-packet" * 12000
    m[marker] = key
    handoff_checkpoint(m, key, action="prepare", payload={
        "stage": "design", "next_stage": "specimen", "result_data": {"private": private},
    })
    pending = c._planning_pending_request()
    assert not pending and not checkpoint(c._state)
    # Wait long enough for the real scenario poller to enter a running cycle.
    c._test_scenario.goal = "Evaluate SEA"
    c._test_scenario.constraints = {"material": "PLA"}
    c._test_scenario.session_id = c._planning_session_id
    c._test_scenario.trigger_message = "테스트 모드"
    c._test_scenario._start_stop_flags = (False, False)
    questions, issued = [], asyncio.Event()

    async def generate(*, prompt):
        packet = json.loads(prompt)
        if packet["operation"] == "test_scenario_opening":
            return SimpleNamespace(text="What can I test?"), "ok"
        assert packet["operation"] == "test_scenario_reply"
        questions.append(packet["pending_request"])
        issued.set()
        return SimpleNamespace(text='{"action":"wait","fields":[]}'), "hold"

    async def submit(message, *, initial=False, pending=None):
        assert initial
        return {"ok": True}

    monkeypatch.setattr(c, "_complete_live_planning_prompt", generate)
    monkeypatch.setattr(c._test_scenario, "_submit", submit)
    job = asyncio.create_task(c._test_scenario._run())
    try:
        await asyncio.sleep(0.3)
        assert not questions and not job.done()
        handoff_checkpoint(m, key, action="defer", payload={
            "condition": "Which material?", "revision": 0, "decision_status": "deferred"})
        assert checkpoint(c._state) == key
        await asyncio.wait_for(issued.wait(), 3)
        assert len(questions) == 1
        req = questions[0]
        assert req["pending_id"] == key and req["kind"] == "runtime_boundary"
        assert req["request"]["wait"]["condition"] == "Which material?"
        assert len(json.dumps(req)) < 6000 and "raw-owner-packet" not in json.dumps(req)
        assert m["orchestrator_checkpoints"][key]["payload"]["result_data"]["private"] == private
        handoff_checkpoint(m, key, action="prepare")
        assert not c._planning_pending_request() and not checkpoint(c._state)
        assert handoff_checkpoint(m, key, action="consume")["consume_now"]
        assert not c._planning_pending_request() and not checkpoint(c._state)
        c._run_task = None
        await asyncio.wait_for(job, 3)
        assert c._test_scenario.status == "complete"
    finally:
        job.cancel()
        await asyncio.gather(job, return_exceptions=True)
