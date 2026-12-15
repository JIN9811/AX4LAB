"""Exercise MAN startup without opening an RS transport or invoking a script."""
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest

from orchestrator.state import Mode, OrchestratorState
from agents.manipulation import preparation as prep


def status(planning=False, tasks=False, vision=False):
    return dict(controller=dict(connected=planning, enabled=planning, state="enabled" if planning else "stale"),
                workcell=dict(connected=planning),
                planning=dict(connected=planning, state="connected" if planning else "stale",
                              revision_current=planning, bed_revision_current=planning),
                tasks=dict(connected=tasks, status=dict(active_run=None, backend=dict(
                    connected=tasks, mode="planning", environment="physical", ready=vision, busy=False,
                    plan_ready=vision, research_binding=1)) if tasks else {}),
                vision=dict(connected=vision))


@pytest.fixture
def run(monkeypatch):
    state = OrchestratorState(run_id="run", experiment_id="exp", mode=Mode.LIVE)
    requests = []
    task = dict(task_id="printer-scale-utm-left", revision=12, target="physical", mode="planning")
    model = AsyncMock(return_value=dict(status="accepted", scope_valid=True, llm_used=True))
    monkeypatch.setattr(prep, "select_manipulation_tool", model)
    data = NS(current=status(), requests=requests, state=state, model=model)
    def call(name, payload):
        if name == "lerobot.manipulation.services":
            return {"services": data.current}
        assert name == "lerobot.manipulation.prepare_service"
        ident = payload["service_id"]
        requests.append(ident)
        data.current = status(True, True, ident == "vision")
        return dict(success=True)
    async def execute(approved=True, guard=lambda: None):
        await prep.ensure_ready(state, NS(tools=NS(call=call)), task, approved=approved, guard=guard)
    data.execute = execute
    return data


@pytest.mark.asyncio
async def test_boot_uses_one_native_proposal_and_reuses_console(run):
    await run.execute()
    assert run.requests == ["planning", "vision"]
    assert run.model.await_args.args[2] == "prepare_rs_services"
    await run.execute(False)
    assert run.model.await_count == 1
    assert run.requests == ["planning", "vision"]


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["approval", "busy", "simulation", "stopped", "rejected", "disabled", "test"])
async def test_never_issue_start_when_not_authorized_or_ambiguous(run, reason):
    if reason in ("busy", "simulation", "disabled"):
        run.current = status(True, True)
        if reason == "busy":
            run.current["tasks"]["status"]["active_run"] = {"id": "other"}
        elif reason == "simulation":
            run.current["tasks"]["status"]["backend"]["environment"] = "isaac_sim"
        else:
            run.current["controller"]["enabled"] = False
    if reason == "test":
        run.state.mode = Mode.TEST
    if reason == "rejected":
        run.model.return_value = dict(status="review_required")
    if reason == "stopped":
        run.model.side_effect = lambda *a, **kw: (setattr(run.state, "stop_requested", True) or run.model.return_value)
    with pytest.raises(RuntimeError):
        await run.execute(reason != "approval")
    assert not run.requests


def test_provider_never_resets_or_rearms_existing_owner(monkeypatch, tmp_path):
    from device_bridges.lerobot.providers.rebot.provider import RebotProvider
    commands = []
    def run(args, **kwargs):
        commands.append(args)
        return NS(returncode=0, stderr="", stdout='{"container_running":false,"motor_pids":[]}')
    monkeypatch.setattr("subprocess.run", run)
    provider = RebotProvider(paths=NS(runtime_root=tmp_path, workcell_root=tmp_path))
    assert provider.prepare_service("planning")["success"]
    assert commands[0][-1] == "status"
    assert commands[1][-2:] == ["start", "--no-auto-reset-errors"]
    monkeypatch.setattr(provider, "service_action", lambda *args: dict(success=True, output='{"motor_pids":[1]}'))
    with pytest.raises(ValueError):
        provider.prepare_service("planning")


def test_serialized_arguments_do_not_grant_robot_access():
    from device_bridges.lerobot.saved_runs import prepare_service
    with pytest.raises(PermissionError):
        prepare_service(None, {"confirm_live_execute":True, "service_id":"planning", "run_id":"foo"})
