import asyncio
from types import SimpleNamespace

import pytest

from agents.base_agent import AgentResult
from agents.equipment import qm100t_cycle as qm


def cycle_for_contact():
    cycle = object.__new__(qm.Cycle)
    cycle.profile_id = qm.PROFILE
    cycle.approach = 642.4
    cycle.values = {'speed': '50', 'end_disp': '35'}
    cycle.contact_started = qm.time.monotonic()
    cycle.contact_samples = []
    cycle.contact_confirmed = False
    return cycle


def measurement(position, load=0, stamp=1):
    return {'received_at': stamp, 'values': {'disp2': position, 'load': load},
            'units': {'load': 'kgf'}}


def test_no_contact_stops_at_ten_mm_not_at_nine_mm():
    cycle = cycle_for_contact()
    cycle.check_contact(measurement(651.4))
    with pytest.raises(qm.QMInterlock) as error:
        cycle.check_contact(measurement(652.4))
    assert error.value.code == 'QM_SPECIMEN_NO_CONTACT'
    assert error.value.evidence['travel_mm'] == pytest.approx(10)


def test_one_load_spike_does_not_disable_missing_specimen_guard():
    cycle = cycle_for_contact()
    cycle.check_contact(measurement(645, 3, 1))
    cycle.check_contact(measurement(646, 0, 1.2))
    with pytest.raises(qm.QMInterlock):
        cycle.check_contact(measurement(653, 0, 1.5))


def test_sustained_contact_allows_normal_compression_and_unloading():
    cycle = cycle_for_contact()
    for stamp in (1, 1.2, 1.4):
        cycle.check_contact(measurement(645, 1, stamp))
    cycle.check_contact(measurement(677.4, 0, 2))
    assert cycle.contact_confirmed


def test_no_contact_timeout_uses_requested_speed(monkeypatch):
    cycle = cycle_for_contact()
    now = cycle.contact_started + 23
    monkeypatch.setattr(qm, 'time', SimpleNamespace(monotonic=lambda: now))
    with pytest.raises(qm.QMInterlock) as error:
        cycle.check_contact(measurement(642.4))
    assert error.value.code == 'QM_SPECIMEN_NO_CONTACT'




@pytest.mark.asyncio
@pytest.mark.parametrize('fault', ['no_contact', 'measurement_lost', 'load_after_stop'])
async def test_monitor_stops_before_slow_gui_wait_finishes_and_keeps_failed_receipt(fault):
    cycle = cycle_for_contact()
    cycle.current = lambda: None
    cycle.state = SimpleNamespace(run_id='trial', experiment_id='E-guard',
                                 current_experiment_spec={'specimen_id': 'E-guard'})
    cycle.scope, cycle.motion_pending = 'scope', True
    cycle.pending_skill = None
    transitions, calls = [], []
    cycle.store = SimpleNamespace(claim_dispatch=lambda **kw: ({'execution_id': 'receipt'}, True),
        transition=lambda eid, state, **kw: transitions.append((state, kw)))
    reads = [0]
    async def read():
        reads[0] += 1
        if reads[0] > 1 and fault == 'measurement_lost':
            raise ValueError('QM Windows measurement unavailable')
        return measurement(642.4 if reads[0] == 1 else 652.5,
                           load=5 if fault == 'load_after_stop' and 'qm100t_stop' in calls else 0)
    cycle.read = read
    released = asyncio.Event()
    async def run_skill(state, ctx, request):
        calls.append(request['skill_id'])
        if request['skill_id'] == 'qm100t_monitor':
            await released.wait()
            return AgentResult(success=False, summary='monitor interrupted', data={})
        assert request['_cancel_requested'] is None
        if request['skill_id'] == 'qm100t_stop':
            assert request['version'] == '0.5.2', 'Testing must not click the adjacent Position stop'
            released.set()
        return AgentResult(success=True, summary='stopped', data={})
    async def settled(*args, **kwargs):
        return 400 if 'qm100t_return_2' in calls else 652.5
    cycle.settled = settled
    with pytest.raises(qm.QMInterlock) as error:
        await asyncio.wait_for(cycle.run(SimpleNamespace(_run_equipment_skill=run_skill), None,
            {'skill_id':'qm100t_monitor', 'version':'0.5.0'}), timeout=2)
    assert error.value.code == ('QM_MEASUREMENT_UNAVAILABLE' if fault == 'measurement_lost' else 'QM_SPECIMEN_NO_CONTACT')
    assert calls == ['qm100t_monitor', 'qm100t_stop']
    assert cycle.pending_skill is None
    assert transitions[-1][0] == 'EFFECT_UNKNOWN'
    assert transitions[-1][1]['recovery']['automatic_stop']['position_stable'] is True
    assert transitions[-1][1]['recovery']['interlock']['failure_code'] == error.value.code
    confirmation = transitions[-1][1]['recovery']['specimen_confirmation']
    assert confirmation['state'] == 'unknown'
    assert confirmation['status'] == 'awaiting_specimen_confirmation'
    assert confirmation['test_number_policy'] == 'deferred'
    assert confirmation['available_test_number_policies'] == ['keep', 'new']
    assert confirmation['automatic_motion_allowed'] is False
    assert confirmation['automatic_retry_allowed'] is False
    if fault == 'no_contact':
        assert error.value.recovery['no_contact_return_allowed'] is True
        assert cycle.no_contact_exit
    elif fault == 'load_after_stop':
        assert error.value.recovery['no_contact_return_allowed'] is False
