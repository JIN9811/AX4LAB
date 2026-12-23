"""The reported platen belongs to the workcell scene after software recovery."""
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import pytest

from app import qm_disposal, run_programs as rp
from device_bridges.lerobot import live_platen
from tests.unit.test_run_programs import devices, saved


@pytest.mark.asyncio
@pytest.mark.parametrize("before,after", [(False, True), (True, False), (False, False)])
async def test_single_platen_read_uses_recovered_workcell(
    before, after, monkeypatch, tmp_path, handoff_no_external
):
    state = saved()
    deps = NS(run_root=tmp_path, agent_context=NS(paths=NS(memory_root=tmp_path)))
    provider = Mock()
    services = NS(controller=NS(_state=state, _deps=deps),
                  _lerobot_bridge=lambda: NS(rebot_provider=provider),
                  _utm_runtime_bridge=lambda: None, _plc_bridge_service=lambda: NS(status=lambda: {}))
    monkeypatch.setattr(rp, "read", lambda *_: (state, "qm_disposal", "v", {"workflow": "w"}))
    monkeypatch.setattr(rp, "idle", lambda _: True)
    monkeypatch.setattr(rp, "models", AsyncMock(return_value=rp.item(True, "Ready")))
    monkeypatch.setattr(rp, "camera", AsyncMock(return_value=rp.item(True, "Live")))
    ticket = Mock()
    monkeypatch.setattr(qm_disposal, "_check_ticket", ticket)
    cell = Mock()
    cell.record_manual.return_value = True
    monkeypatch.setattr(rp, "Workcell", lambda _: cell)
    provider.can_status.return_value = {"ready": True}
    rows = devices(True)
    rows["workcell"]["connected"] = False
    rows["tasks"] = dict(connected=True, status={"backend": dict(
        connected=True, environment="physical", mode="planning", research_binding=1,
        ready=True, plan_ready=True, busy=False)})
    rows["vision"]["connected"] = True
    provider.service_status.return_value = {"services": rows}

    def start(name, op, args):
        ticket.assert_called_once_with(state, tmp_path / state.run_id, tmp_path, "w")
        rows["workcell"]["connected"] = True
        return {"success": True}

    def surface(_):
        current = rows["workcell"]["connected"]
        return dict(ready=after if current else before, note="current" if current else "prior")

    provider.service_action.side_effect = start
    observe = Mock(side_effect=surface)
    monkeypatch.setattr(live_platen, "observe", observe)
    result = await rp.programs(services, state.run_id, "v")
    provider.service_action.assert_called_once_with("workcell", "start", {"mode": "planning", "auto_reset_errors": False})
    observe.assert_called_once_with(provider)
    assert result["programs"]["robot"]["ready"]
    assert result["ready"] is after
    assert result["programs"]["platen"] == rp.item(after, "current")
    assert result["actuation_performed"] is False
