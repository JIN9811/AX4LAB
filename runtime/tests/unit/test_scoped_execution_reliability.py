"""Only decisions may be retried; equipment commands are not model calls."""
import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from orchestrator.state import Mode, OrchestratorState, Stage


def state():
    return OrchestratorState(run_id="run", experiment_id="experiment", stage=Stage.BO, mode=Mode.TEST)


def test_failed_specimen_does_not_announce_a_vision_handoff():
    from orchestrator.supervisor import build_orchestrator_followup
    result = build_orchestrator_followup(
        state=state(), stage=Stage.SPECIMEN, trigger="fatal_error", next_stage=Stage.ERROR,
        payload={"status":"error", "error":"Mesh face budget exceeded"},
    )
    assert result["status"] == "error" and not result["next_agent"]
    assert "Vision" not in result["recommendation"]
    assert "specimen" in result["recommendation"]


def test_cycle_retry_budget_does_not_leak_or_reset_mid_cycle():
    from orchestrator.cycle_progress import record_guardian_completion
    from policies.retry_policy import bump_retry, should_retry
    s = state()
    bump_retry(s, "bo")
    bump_retry(s, "bo")
    assert not should_retry(s, "bo", 2)
    record_guardian_completion(s)
    assert should_retry(s, "bo", 2)
    assert s.run_metadata["completed_cycle_retries"]["1"] == {"bo": 2}
    assert bump_retry(s, "bo") == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["recover", "timeout", "stopped"])
async def test_retry_handoff_review_only_once_on_timeout(outcome):
    from orchestrator.handoff_boundary import review_handoff
    s = state()
    calls = []
    async def run(*args, **kwargs):
        calls.append(1)
        if outcome == "stopped":
            s.safe_stop_requested = True
        if len(calls) == 1 or outcome == "timeout":
            raise TimeoutError()
        return SimpleNamespace(data={"orchestration_decision": {"status":"prepared"}})
    args = dict(state=s, ctx=None, registry=SimpleNamespace(get=lambda name: SimpleNamespace(run=run)),
        catalog=SimpleNamespace(describe=lambda *args: []), key="done", candidate="guardian",
        payload={"result": {"completed": True}}, settings={})
    result = await review_handoff(**args)
    assert result["status"] == ("prepared" if outcome == "recover" else "deferred")
    assert len(calls) == (1 if outcome == "stopped" else 2)
    await review_handoff(**args)
    assert len(calls) == (1 if outcome == "stopped" else 2)


def command():
    return dict(mtc_task=dict(task_id="test", revision=1, target="isaac", mode="planning"),
                research=dict(run_id="run", experiment_id="exp", specimen_id="spec", loop_id="loop-0"),
                runtime_mode="test", confirm_live_execute=False, dry_run=False, session_id="session")


@pytest.mark.asyncio
@pytest.mark.parametrize("existed", [False, True])
async def test_lost_ack_reconciles_only_a_new_run(monkeypatch, existed):
    from device_bridges.lerobot import saved_runs
    data = command()
    calls = []
    async def reply(method, path, target, body=None):
        if path == "/status":
            return {"backend": {"research_binding":1, "mode":"planning", "environment":"isaac_sim"}}
        if method == "POST":
            calls.append(path)
            raise HTTPException(504)
        row = {**data["mtc_task"], "id":"a"*32, "execution_target":"isaac", "status":"SUCCEEDED",
               "research":{**data["research"],"target":"isaac"}}
        return {"runs":[row] if existed or calls else []}
    monkeypatch.setattr(saved_runs, "_request", reply)
    if existed:
        with pytest.raises(ValueError):
            await saved_runs._call("start", data)
        assert calls == []
    else:
        result = await saved_runs._call("start", data)
        assert result["robot_run_id"] == "a"*32
        assert calls == ["/runs"]


@pytest.mark.asyncio
async def test_cancelled_poll_requests_cancellation_and_retains_evidence():
    from agents.manipulation.saved_task import execute
    s = state()
    started = asyncio.Event()
    calls = []
    async def invoke(ctx, name, payload):
        calls.append(name)
        started.set()
        return {"ok":True, "status":"CANCELING" if name.endswith("cancel") else "RUNNING", "robot_run_id":"b"*32}
    job = asyncio.create_task(execute(SimpleNamespace(_call_tool=invoke), s, None, command()))
    await asyncio.wait_for(started.wait(), 1)
    job.cancel()
    with pytest.raises(asyncio.CancelledError):
        await job
    assert calls == ["lerobot.manipulation.start", "lerobot.manipulation.cancel"]
    assert s.run_metadata["mtc_execution"]["status"] == "CANCELING"
    assert s.run_metadata["mtc_execution"]["receipt"]["robot_run_id"] == "b"*32


@pytest.mark.asyncio
@pytest.mark.parametrize("known", [False, True])
async def test_resume_saved_task_does_not_start_again_or_ignore_a_stop(known):
    from agents.manipulation.saved_task import execute
    s = state()
    s.run_metadata["mtc_execution"] = dict(command(), robot_run_id="b"*32 if known else None)
    calls = []

    async def invoke(ctx, name, payload):
        calls.append(name)
        s.stop_requested = True
        return {"ok": True, "status": "SUCCEEDED", "robot_run_id": "b"*32}

    result = await execute(SimpleNamespace(_call_tool=invoke), s, None, command())
    assert calls == (["lerobot.manipulation.status"] if known else [])
    assert not result["ok"]
    if known:
        assert s.run_metadata["mtc_execution"]["receipt"]["status"] == "SUCCEEDED"
    else:
        assert result["failure_code"] == "MTC_STATUS_REVIEW_REQUIRED"


@pytest.mark.asyncio
async def test_console_gap_retries_status_only_and_keeps_the_receipt(monkeypatch):
    from agents.manipulation.saved_task import execute
    from unittest.mock import AsyncMock
    s, job = state(), "c"*32
    replies = [{"ok": True, "status": "RUNNING", "robot_run_id": job},
               {"ok": False, "status": "UNKNOWN", "robot_run_id": job, "retryable_status": True},
               {"ok": True, "status": "SUCCEEDED", "robot_run_id": job}]
    calls = []
    async def invoke(ctx, name, request):
        calls.append(name.rsplit(".", 1)[1])
        if len(calls) > 1:
            assert request["robot_run_id"] == job
            assert s.run_metadata["mtc_execution"]["status"] == "RUNNING"
        return replies.pop(0)
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    result = await execute(SimpleNamespace(_call_tool=invoke), s, None, command())
    assert result["ok"] and calls == ["start", "status", "status"]


@pytest.mark.asyncio
async def test_status_continuation_cannot_fall_through_to_start():
    from agents.manipulation.saved_task import execute
    from unittest.mock import AsyncMock
    agent = SimpleNamespace(_call_tool=AsyncMock())
    response = await execute(agent, state(), None, command(), resume="c"*32)
    assert not response["ok"]
    agent._call_tool.assert_not_awaited()


def test_mtc_clearance_preserves_first_failure_for_display():
    from utils.utm_clear_cycle import _result
    execution = dict(state="error", specimen_id="example", failure_code="RS_REMOVAL_EVIDENCE_REQUIRED",
                     task_failure=dict(first_failure=dict(node="grasp", detail="No IK candidate")))
    reply = _result(execution)
    assert not reply.success and reply.summary == "No IK candidate"
    assert reply.data["failure_code"] == execution["failure_code"]
