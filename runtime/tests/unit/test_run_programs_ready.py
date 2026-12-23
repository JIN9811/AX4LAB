"""Software assistance can finish while its reservation is being acquired."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app import run_programs
from tests.unit.test_run_programs import devices, saved


@pytest.mark.asyncio
@pytest.mark.parametrize("missing", ["workcell", "tasks", "vision"])
async def test_helper_already_ready_is_not_started_twice(missing, monkeypatch, tmp_path, handoff_no_external):
    from copy import deepcopy
    ready = devices(True)
    ready["tasks"] = dict(connected=True, status={"backend": dict(
        connected=True, environment="physical", mode="planning", research_binding=1,
        ready=True, plan_ready=True, busy=False, execution_recovery=dict(state="ready", home_hold=True))})
    ready["vision"]["connected"] = True
    initial = deepcopy(ready)
    initial[missing] = dict(connected=False)
    provider = Mock()
    provider.service_status.side_effect = [{"services": rows} for rows in (initial, ready, ready)]
    cell = Mock()
    cell.begin_support.return_value = "temporary"
    cell.record_manual.return_value = True
    monkeypatch.setattr(run_programs, "Workcell", lambda root: cell)
    ns = SimpleNamespace
    services = ns(_lerobot_bridge=lambda: ns(rebot_provider=provider),
                  controller=ns(_deps=ns(agent_context=ns(paths=ns(memory_root=tmp_path)))))
    state = saved()
    result = await run_programs.robot(services, state, lambda: None)
    assert result["ready"] and result["home_hold"]
    assert provider.service_status.call_count == 3
    provider.service_action.assert_not_called()
    cell.begin_support.assert_called_once_with(state, missing)
    cell.record_manual.assert_called_once_with("temporary", {"not_dispatched": True}, synchronous=True)


def test_unsettled_controller_does_not_count_as_ready(handoff_no_external):
    rows = devices(True)
    rows["controller"]["interrupted"] = True
    provider = Mock()
    provider.service_status.return_value = {"services": rows}
    cell = Mock()
    with pytest.raises((ValueError, RuntimeError)):
        run_programs.start_helper(provider, cell, saved(), "tasks", lambda: None)
    provider.service_action.assert_not_called()
    cell.record_manual.assert_called_once_with(cell.begin_support.return_value, {"not_dispatched": True}, synchronous=True)
