"""A fresh transport sample is not proof that the instrument finished zeroing."""
from types import SimpleNamespace

import pytest

from agents.base_agent import AgentResult
from agents.equipment import qm100t_cycle as qm


def rig(monkeypatch, load_at, *, stale=False, position_at=lambda t: 642.4):
    clock = [100.]
    monkeypatch.setattr(qm, 'time', SimpleNamespace(time=lambda: clock[0], monotonic=lambda: clock[0]))
    async def sleep(seconds):
        clock[0] += seconds
    monkeypatch.setattr(qm.asyncio, 'sleep', sleep)
    cycle = object.__new__(qm.Cycle)
    cycle.profile_id = qm.PROFILE
    cycle.current = lambda: None
    cycle.state = SimpleNamespace(run_id='run-zero', experiment_id='E-zero',
        current_experiment_spec={'specimen_id':'E-zero'})
    cycle.scope, cycle.values = 'scope', {'test_no':'E-zero', 'sample_no':'0'}
    cycle.approach, cycle.motion_pending = 642.4, False
    calls, transitions = [], []
    cycle.store = SimpleNamespace(claim_dispatch=lambda **kw: ({'execution_id':'receipt'},True),
        transition=lambda eid,state,**kw: transitions.append((state,kw)))
    async def read():
        return {'received_at':100. if stale else clock[0], 'source':'serial_auxiliary',
            'session_id':'same-window', 'units':{'load':'kgf'},
            'values':{'load':load_at(clock[0]-100.), 'disp1':0., 'disp2':position_at(clock[0]-100.)}}
    cycle.read = read
    async def run_skill(state, ctx, request):
        calls.append(request['skill_id'])
        return AgentResult(success=True, summary='zero clicked', data={})
    return cycle, SimpleNamespace(_run_equipment_skill=run_skill), calls, transitions, clock


@pytest.mark.asyncio
async def test_zero_waits_for_delayed_instrument_update_without_reclick(monkeypatch):
    cycle, agent, calls, transitions, clock = rig(monkeypatch, lambda t: 2.2 if t < .7 else 0.)
    result = await cycle.run(agent, None, {'skill_id':'qm100t_zero_before_start'})
    assert result.success
    assert clock[0] >= 101.
    assert calls == ['qm100t_zero_before_start']
    assert transitions[-1][0] == 'COMPLETED'
    assert transitions[-1][1]['completion']['zero_verification']['verified']


@pytest.mark.asyncio
async def test_zero_spike_resets_stability_window(monkeypatch):
    cycle, _, _, _, clock = rig(monkeypatch, lambda t: .2 if .2 <= t < .5 else 0.)
    receipt = await cycle.wait_zero(100.)
    assert receipt['verified']
    assert clock[0] >= 100.8


@pytest.mark.asyncio
@pytest.mark.parametrize('stale', [False, True])
async def test_zero_timeout_retains_readings_and_does_not_weaken_threshold(monkeypatch, stale):
    cycle, agent, calls, transitions, clock = rig(monkeypatch, lambda _: 0. if stale else .2, stale=stale)
    with pytest.raises(qm.QMInterlock) as error:
        await cycle.run(agent, None, {'skill_id':'qm100t_zero_before_start'})
    assert error.value.code == 'QM_ZERO_NOT_CONFIRMED'
    assert error.value.evidence['last_measurement']['values']['load'] == (0. if stale else .2)
    assert 105 <= clock[0] < 105.2
    assert calls == ['qm100t_zero_before_start']
    assert transitions[-1][1]['recovery']['interlock']['evidence'] == error.value.evidence


@pytest.mark.asyncio
async def test_position_change_during_zero_wait_blocks(monkeypatch):
    cycle, _, _, _, _ = rig(monkeypatch, lambda _:0., position_at=lambda t:642.4 if t < .2 else 643.)
    with pytest.raises(qm.QMInterlock) as error:
        await cycle.wait_zero(100.)
    assert error.value.code == 'QM_ZERO_POSITION_CHANGED'


@pytest.mark.asyncio
async def test_cancel_is_honored_while_zero_is_pending(monkeypatch):
    cycle, _, _, _, clock = rig(monkeypatch, lambda _:2.)
    def current():
        if clock[0] >= 100.2:
            raise ValueError('cancelled')
    cycle.current = current
    with pytest.raises(ValueError, match='cancelled'):
        await cycle.wait_zero(100.)
