from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from agents.base_agent import AgentResult
from agents.equipment import qm100t_cycle as qm


@pytest.mark.asyncio
async def test_return_wait_restarts_stability_window_while_absolute_position_changes(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(qm, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    async def tick(seconds):
        clock[0] += seconds
    monkeypatch.setattr(qm.asyncio, "sleep", tick)
    cycle = object.__new__(qm.Cycle)
    cycle.profile_id = qm.PROFILE
    cycle.current = lambda: None
    cycle.read = AsyncMock(side_effect=lambda: {"received_at": clock[0], "values": {"disp2": min(max(clock[0]-1, 0), 10)}})
    position = await cycle.settled(0, stable_s=3, timeout_s=600)
    assert position == 10
    assert 14 <= clock[0] < 15


@pytest.mark.asyncio
async def test_observer_waits_for_motion_and_dispatches_registered_stop_on_failure():
    calls, transitions = [], []
    cycle = object.__new__(qm.Cycle)
    cycle.profile_id = qm.PROFILE
    cycle.current = lambda: None
    cycle.read = AsyncMock(return_value={"values": {"disp2": 500}})
    cycle.state = SimpleNamespace(run_id="trial", experiment_id="E-123", current_experiment_spec={"specimen_id": "E-123"})
    cycle.scope, cycle.values, cycle.motion_pending = "scope", {}, True
    cycle.store = SimpleNamespace(claim_dispatch=lambda **kw: ({"execution_id": "receipt"}, True),
                                 transition=lambda eid, state, **kw: transitions.append((state, kw)))
    async def settled(after, **kwargs):
        calls.append(("settled", kwargs))
        return 500
    async def run_skill(state, ctx, request):
        calls.append((request["skill_id"], request))
        if request['skill_id'] == 'qm100t_stop':
            assert request['version'] == '0.5.3', 'Positioning must use its dedicated stop'
        return AgentResult(success=request["skill_id"] == "qm100t_stop", summary="flash missing", data={})
    cycle.settled = settled
    with pytest.raises(ValueError, match="flash missing"):
        await cycle.run(SimpleNamespace(_run_equipment_skill=run_skill), None,
                        {"skill_id": "qm100t_observe_start_flash", "version": "0.5.1"})
    assert [call[0] for call in calls] == ["settled", "qm100t_observe_start_flash", "qm100t_stop", "settled"]
    assert calls[0][1] == {"stable_s": 3, "timeout_s": 600}
    assert transitions[-1][0] == "EFFECT_UNKNOWN"
    assert transitions[-1][1]["recovery"]["automatic_stop"]["command_ok"] is True
    assert transitions[-1][1]["recovery"]["automatic_stop"]["position_stable"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize('load', [0, 1])
async def test_return_retry_waits_for_standstill_and_never_repeats_twice(load):
    import asyncio
    calls = []
    stable = asyncio.Event()
    cycle = object.__new__(qm.Cycle)
    cycle.profile_id = qm.PROFILE
    cycle.state, cycle.values, cycle.return_retries = None, {}, set()
    async def settled(*args, **kwargs):
        assert kwargs['stable_s'] == 3
        await stable.wait()
        calls.append('stable')
        return 600.
    cycle.settled = settled
    cycle.read = AsyncMock(return_value={'units':{'load':'kgf'}, 'values':{'load':load}})
    async def run_skill(state, ctx, request):
        calls.append(request)
        return AgentResult(success=True, summary='return sent', data={})
    agent = SimpleNamespace(_run_equipment_skill=run_skill)
    request = {'skill_id':'qm100t_return_3', 'version':'0.5.1', 'sequence_id':'original-return'}
    pending = asyncio.create_task(cycle.repeat_return_once(agent, None, request))
    await asyncio.sleep(.01)
    assert not calls, 'Do not click again while motion is unconfirmed'
    stable.set()
    if load:
        with pytest.raises(ValueError, match='무부하'): await pending
        assert calls == ['stable']
    else:
        assert await pending
        assert calls[1]['skill_id'] == 'qm100t_return_3'
        assert calls[1]['sequence_id'] == 'original-return-return-retry-1'
        count = len(calls)
        assert await cycle.repeat_return_once(agent, None, request) is False
        assert len(calls) == count
