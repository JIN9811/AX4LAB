"""Run and Resume share a reviewed service scope, never a task submission."""
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
import pytest
from app import main, rs_startup
from agents.manipulation import preparation
from tests.unit.test_man_continuation import state, services
from orchestrator.approval_binding import fingerprint

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("handoff_no_external")]


@pytest.mark.parametrize("missing", ["tasks", "workcell", "vision", "planning", "ready", "busy"])
async def test_restore_only_missing_service(monkeypatch, missing):
    s = state()
    s.is_paused = True
    s.run_metadata["orchestrator_planning_boundary"] = dict(key="cell", workcell_review_required=True)
    boundary = s.run_metadata["orchestrator_planning_boundary"]
    s.run_metadata["rs_preparation"] = dict(removal_review={"id": 5})
    task = dict(target="physical", mode="planning", task_id="transfer", revision=8)
    inputs = dict(mtc_task=task, device_revision="v")
    rows = services(missing)
    if missing == "workcell":
        rows["workcell"]["connected"] = False
    if missing == "planning":
        rows["controller"] = dict(connected=False, state="stale", restore_owner_pid=12345)
        rows["planning"]["lifecycle"] = dict(phase="ready")
    dispatch = []

    def call(name, payload):
        if name == "lerobot.manipulation.services":
            return dict(services=services("ready") if dispatch else rows)
        assert name == "lerobot.manipulation.prepare_service"
        assert s.is_paused and payload["run_id"] == s.run_id
        dispatch.append(payload["service_id"])
        return {"success": True}

    c = NS(_state=s, _run_workcell=("cell", inputs), _rs_service_review=(boundary,fingerprint(inputs)),
           _active_safety_sources=lambda: [], _is_planning_test_spec=lambda _: False,
           _execution_context_for_owner=lambda *_: NS(tools=NS(call=call)))
    monkeypatch.setattr(main.app.state.experiment_devices, "snapshot", lambda: dict(revision="v"))
    choice = AsyncMock(return_value=dict(status="accepted",scope_valid=True,llm_used=True))
    monkeypatch.setattr(preparation, "select_manipulation_tool", choice)
    await rs_startup.resume_services(c, current=lambda: True)
    assert dispatch == ([] if missing in ("busy", "ready") else [missing])
    assert s.is_paused and s.run_metadata["rs_preparation"]["removal_review"] == {"id": 5}
    # A journal reload has no process-local review.
    c._rs_service_review = None
    await rs_startup.resume_services(c, current=lambda: False)
    assert choice.await_count == len(dispatch)


async def test_resume_planner_without_second_motor_owner(monkeypatch):
    import json
    from unittest.mock import Mock
    from device_bridges.lerobot.providers.rebot.provider import RebotProvider
    rows = services("ready")
    rows["planning"].update(connected=False, container_running=False)
    assert preparation._inspect(rows) == "planning"
    info = dict(motor_pids=[422],enabled=True,status_age_s=.02,container_running=False,
                tracking=dict(left=False,right=False))
    provider = RebotProvider()
    action = Mock(side_effect=[dict(success=True, output=json.dumps(info)), dict(success=True),
                               dict(success=True, output=json.dumps(dict(info, hold_requested=True)))])
    monkeypatch.setattr(provider,"service_action",action)
    assert provider.prepare_service("planning")["success"]
    assert action.call_args.args == ("planning","start",dict(mode="planning",auto_reset_errors=False,headless=True))
    assert provider.prepare_service("planning")["not_dispatched"]
    assert action.call_count == 3
