"""MAN preparation under initial scene synchronization. All tools are in-memory fakes."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from agents.manipulation import preparation
from tests.unit.test_man_continuation import services, state

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("handoff_no_external")]


def pending(helper):
    rows = services(helper)
    rows["planning"].update(state="pending", revision_current=False)
    return rows


def prepare(monkeypatch, snapshots, *, approved=True, accepted=True):
    run = state()
    decision = AsyncMock(return_value=dict(status="accepted" if accepted else "review_required",
                                          scope_valid=True, llm_used=True))
    monkeypatch.setattr(preparation, "select_manipulation_tool", decision)
    monkeypatch.setattr(preparation.asyncio, "sleep", AsyncMock())
    samples = iter(snapshots)
    starts = []

    def call(tool, request):
        if tool == "lerobot.manipulation.services":
            rows = next(samples, None)
            assert rows is not None, "Unexpected extra status check"
            return dict(services=rows)
        assert tool == "lerobot.manipulation.prepare_service"
        starts.append(request["service_id"])
        return {"success": True}

    ctx = SimpleNamespace(tools=SimpleNamespace(call=Mock(side_effect=call)))
    task = dict(target="physical", mode="planning")
    operation = preparation.ensure_ready(run, ctx, task, approved=approved, guard=lambda: None)
    return operation, run, decision, starts


@pytest.mark.parametrize("helper", ["tasks", "vision"])
@pytest.mark.parametrize("became_ready", [False, True])
async def test_pending_scene_then_missing_helper_gets_one_review(monkeypatch, helper, became_ready):
    observed = "ready" if became_ready else helper
    operation, run, decision, starts = prepare(monkeypatch, [
        pending(helper), services(helper), services(observed), services("ready")])
    await operation
    decision.assert_awaited_once()
    assert decision.await_args.args[3]["status"]["first_required"] == helper
    assert starts == ([] if became_ready else [helper])
    assert run.run_metadata["rs_preparation"]["phase"] == "verifying"


@pytest.mark.parametrize("case", ["unapproved", "declined", "new_helper", "planning", "busy", "timeout"])
async def test_initial_sync_never_authorizes_changed_or_unreviewed_start(monkeypatch, case):
    rows = services("tasks")
    if case == "new_helper":
        rows = services("vision")
    if case == "planning":
        rows = dict(controller=dict(connected=False, state="stale"), planning=dict(connected=False, state="stale"),
                    tasks=dict(connected=False), vision=dict(connected=False), workcell=dict(connected=True))
    if case == "busy":
        rows = services("busy")
    if case == "timeout":
        monkeypatch.setattr(preparation, "monotonic", Mock(side_effect=[0, 60]))
    operation, run, decision, starts = prepare(monkeypatch, [pending("tasks"), rows],
        approved=case != "unapproved", accepted=case != "declined")
    with pytest.raises(RuntimeError):
        await operation
    assert decision.await_count == int(case == "declined")
    assert not starts
    assert run.run_metadata["rs_preparation"]["phase"] == "blocked"


@pytest.mark.parametrize("case", ["disappeared_again", "changed_during_review", "late_review", "stopped"])
async def test_pending_scene_cannot_expand_the_review(monkeypatch, case):
    snapshots = [pending("tasks"), services("tasks"), services("tasks")]
    if case == "disappeared_again":
        snapshots.insert(1, pending("ready"))
    if case == "changed_during_review":
        snapshots[-1] = services("vision")
    operation, run, decision, starts = prepare(monkeypatch, snapshots)

    clock = Mock(return_value=0)
    monkeypatch.setattr(preparation, "monotonic", clock)

    async def review(*args):
        if case == "late_review":
            clock.return_value = 61
        if case == "stopped":
            run.stop_requested = True
        return dict(status="accepted", scope_valid=True, llm_used=True)

    decision.side_effect = review
    with pytest.raises(RuntimeError):
        await operation
    assert not starts
    assert decision.await_count == int(case != "disappeared_again")
    assert run.run_metadata["rs_preparation"]["phase"] == "blocked"


def partial_session():
    rows = services("vision")
    rows["controller"] = dict(connected=False, state="stale", restore_owner_pid=99999999)
    rows["planning"].update(connected=False, state="disconnected", lifecycle=dict(phase="ready"))
    rows["workcell"]["connected"] = False
    return rows


async def test_missing_owner_with_surviving_console_resumes_same_preparation(monkeypatch):
    interrupted = partial_session()
    operation, run, decision, starts = prepare(monkeypatch, [
        interrupted, interrupted, services("sync"), services("ready")])
    await operation
    assert decision.await_args.args[3]["status"]["operation"] == "restore_idle_owner"
    assert starts == ["planning"]
    assert run.run_metadata["rs_preparation"]["phase"] == "verifying"


@pytest.mark.parametrize("case", ["busy", "no_startup", "unverified", "competition"])
async def test_no_replacement_when_another_session_owns_feedback(monkeypatch, case):
    rows = partial_session()
    if case == "busy":
        rows["tasks"]["status"]["backend"]["busy"] = True
    if case == "unverified":
        del rows["controller"]["restore_owner_pid"]
    operation, _, _, starts = prepare(monkeypatch, [rows, services("ready")], approved=case != "no_startup")
    if case == "competition":
        await operation
    else:
        with pytest.raises(RuntimeError):
            await operation
    assert starts == []


async def test_late_heartbeat_recovers_without_start_or_decision(monkeypatch):
    waiting = services("ready")
    waiting["controller"] = dict(connected=False, state="stale", feedback_pending=True)
    operation, _, decision, starts = prepare(monkeypatch, [waiting, services("ready")], approved=False)
    await operation
    decision.assert_not_called()
    assert not starts
