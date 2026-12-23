"""MTC pre-execution refusals, separate from unacknowledged starts. Offline only."""
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from agents.manipulation import decision, saved_task
from device_bridges.lerobot import live_platen, saved_runs
from experiments import removal
from experiments.device_selection import RS
from orchestrator.state import Mode, OrchestratorState, Stage
from utils.utm_clear_cycle import TASK_ID, scope

pytestmark = pytest.mark.usefixtures("handoff_no_external")
OWNER = "Planning owner unavailable: output disabled, held, faulted, or owner feedback stale"


@pytest.fixture
def console(monkeypatch):
    task = dict(task_id=removal.AUTO_TASK, revision=2, target="physical", mode="planning")
    research = dict(run_id="run", experiment_id="exp", specimen_id="sample", loop_id="loop-0", print_job_id="77")
    req = dict(mtc_task=task, research=research, dry_run=False, confirm_live_execute=True, runtime_mode="live")
    state = dict(active_run=None, backend=dict(research_binding=1, environment="physical", mode="planning",
                                              connected=True, ready=True, busy=False, unresolved=False))
    run = dict(task, id="a"*32, status="STARTING", research=dict(research, target="physical"))
    c = SimpleNamespace(request=req, status=state, run=run, calls=[], before=[], after=[],
                        conflict=HTTPException(409, OWNER))

    async def exchange(method, path, target, data=None):
        c.calls.append((method, path))
        assert target == "physical"
        if (method, path) == ("GET", "/status"):
            return c.status
        if (method, path) == ("GET", "/runs"):
            rows = c.after if ("POST", "/runs") in c.calls else c.before
            if isinstance(rows, Exception):
                raise rows
            return dict(runs=deepcopy(rows))
        if (method, path) == ("POST", "/runs"):
            assert data["research"] == run["research"]
            if c.conflict:
                raise c.conflict
            return run
        assert (method, path) == ("GET", "/runs/" + run["id"])
        raise c.conflict

    monkeypatch.setattr(saved_runs, "_request", exchange)
    monkeypatch.setattr(saved_runs, "reviewed_removal", AsyncMock(return_value=True))
    monkeypatch.setattr(live_platen, "observe", lambda provider: {"ready": True})
    return c


@pytest.mark.parametrize("reason,code", [(OWNER, "RS_PLANNING_OWNER_UNAVAILABLE"),
                                        ("MTC action unavailable", "RS_PLANNING_NOT_READY")])
def test_negative_console_readiness_prevents_a_post(console, reason, code):
    console.status["backend"].update(ready=False, message=reason, execution_recovery=dict(state="hold"))
    result = saved_runs.call("start", console.request)
    assert result == dict(ok=False, status="REFUSED", not_dispatched=True, admission="preflight",
                          failure_code=code, message=reason, owner_state="hold")
    assert console.calls == [("GET", "/status"), ("GET", "/runs")]


def test_ready_owner_then_console_pre_id_conflict_requires_unchanged_history(console):
    console.before = console.after = [dict(console.run, task_id="printer-scale-utm-left", status="SUCCEEDED")]
    result = saved_runs.call("start", console.request)
    assert result == dict(ok=False, status="REFUSED", not_dispatched=True, admission="console_rejected",
                          failure_code="RS_PLANNING_OWNER_UNAVAILABLE", message=OWNER)
    assert console.calls == [("GET", "/status"), ("GET", "/runs"), ("POST", "/runs"), ("GET", "/runs")]


@pytest.mark.parametrize("case", ["new_run", "different_run", "history_lost", "unknown_409", "timeout",
                                  "gateway", "unavailable", "prior", "active", "busy", "unresolved",
                                  "bound_id", "bad_history", "poll"])
def test_uncertain_or_existing_execution_never_becomes_a_refusal(console, case):
    action = "start"
    if case == "new_run":
        console.after = [console.run]
    elif case == "different_run":
        console.after = [dict(console.run, task_id="other")]
    elif case == "history_lost":
        console.after = HTTPException(503, "Offline")
    elif case == "unknown_409":
        console.conflict = HTTPException(409, OWNER + " while executing")
    elif case in ("timeout", "gateway", "unavailable"):
        console.conflict = HTTPException({"timeout":504, "gateway":502, "unavailable":503}[case], OWNER)
    elif case == "poll":
        action = "status"
        console.request.update(robot_run_id=console.run["id"])
    else:
        console.status["backend"].update(ready=False, message=OWNER)
        if case == "prior":
            console.before = [console.run]
        elif case == "active":
            console.status["active_run"] = console.run
        elif case in ("busy", "unresolved"):
            console.status["backend"][case] = True
        elif case == "bound_id":
            console.request.update(robot_run_id=console.run["id"])
        elif case == "bad_history":
            console.before = {}
    result = saved_runs.call(action, console.request)
    assert result["status"] == "UNKNOWN" and result["failure_code"] == "MTC_STATUS_REVIEW_REQUIRED"
    assert "not_dispatched" not in result and "admission" not in result
    assert console.calls.count(("POST", "/runs")) == int(case in (
        "new_run", "different_run", "history_lost", "unknown_409", "timeout", "gateway", "unavailable"))


@pytest.mark.parametrize("timeout", [None, 502, 504])
def test_accepted_start_or_recovered_acknowledgement_preserves_run(console, timeout):
    console.conflict = HTTPException(timeout, "Lost acknowledgement") if timeout else None
    console.after = [console.run]
    result = saved_runs.call("start", console.request)
    assert result["ok"] and result["robot_run_id"] == console.run["id"]
    assert result["status"] == "STARTING" and "not_dispatched" not in result
    assert console.calls.count(("POST", "/runs")) == 1


@pytest.mark.parametrize("phase", ["preflight", "console_rejected"])
async def test_man_preserves_pre_id_cause_for_removal_review(console, monkeypatch, phase):
    state = OrchestratorState(run_id="run", experiment_id="exp", mode=Mode.LIVE, stage=Stage.MANIPULATION)
    state.current_experiment_spec = dict(specimen_id="sample", specimen_size_mm=[50]*3,
                                         experiment_devices={"robot": RS})
    removal.issue(state, console.request["mtc_task"])
    state.run_metadata["specimen_result"] = dict(specimen_id="sample", print_job_id="77")
    clear = state.run_metadata["utm_clear_execution"] = dict(scope(state), state="requested",
                                                            session_id="clear", task_id=TASK_ID)
    if phase == "preflight":
        console.status["backend"].update(ready=False, message=OWNER, execution_recovery=dict(state="hold"))
    monkeypatch.setattr(decision, "select_manipulation_tool", AsyncMock(return_value=dict(status="accepted")))

    async def tool(ctx, name, payload):
        assert name == "lerobot.manipulation.start"
        return await saved_runs._call("start", payload)

    await saved_task.clear_fixture(SimpleNamespace(_call_tool=tool), state, None, clear)
    record = state.run_metadata["mtc_clear_execution"]
    assert record["status"] == "REFUSED" and not record.get("robot_run_id")
    assert clear["state"] == "error" and clear["failure_code"] == "RS_REMOVAL_EVIDENCE_REQUIRED"
    assert clear["task_failure"] == {k:v for k, v in record["receipt"].items() if k != "ok"}
    assert clear["task_failure"]["admission"] == phase and clear["task_failure"]["not_dispatched"] is True
    assert not clear["removal_evidence"] and not removal.verified(state, clear)
    assert console.calls.count(("POST", "/runs")) == int(phase == "console_rejected")
