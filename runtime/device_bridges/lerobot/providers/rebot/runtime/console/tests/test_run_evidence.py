"""The same saved task can run manually or with a research identity."""
import time

import pytest

from rebot_tasks.runs import RunController
from rebot_tasks.store import Conflict, TaskStore
from test_model import task
from test_runs import Runtime


def test_context_deduplicates_without_changing_the_task(tmp_path):
    store = TaskStore(tmp_path)
    store.save('demo', task(), None)
    rt = Runtime()
    controller = RunController(store, rt)
    original = controller.start('demo', 1, 'simulation')
    rt.done('SUCCEEDED', '')
    context = dict(run_id='run', experiment_id='exp', loop_id='loop-1', specimen_id='sample', target='physical')
    linked = controller.start('demo', 1, 'simulation', context)
    assert linked['xml_sha256'] == original['xml_sha256']
    assert linked['id'] != original['id']
    rt.done('SUCCEEDED', '')
    restarted = RunController(store, Runtime())
    assert restarted.start('demo', 1, 'simulation', context)['id'] == linked['id']
    with pytest.raises(Conflict):
        restarted.start('demo', 2, 'simulation', context)
    with pytest.raises(ValueError):
        restarted.start('demo', 1, 'simulation', dict(context, specimen_id=''))


@pytest.mark.parametrize('outcome', ['measured', 'unavailable', 'foreign', 'stale'])
def test_measurement_does_not_change_the_motion_outcome(tmp_path, outcome):
    store = TaskStore(tmp_path)
    store.save('demo', task(), None)
    rt = Runtime()
    rt.health = lambda: dict(mode='planning', connected=True, ready=True)
    controller = RunController(store, rt)
    run = controller.start('demo', 1, 'planning')
    job = dict(job_id='weigh', operation='run', project_id='demo', source='held', revision=1,
               node_id='w1', run_id=run['id'], measurement_state='measured',
               measurement_at=time.time(), weight_g=31.37, weight_sequences=[1, 2, 3])
    if outcome == 'foreign':
        job['run_id'] = 'other'
    elif outcome == 'stale':
        job['measurement_at'] -= 60
    elif outcome == 'unavailable':
        job['measurement_state'] = 'unavailable'
    rt.mtc_transfer_status = lambda: job
    rt.accepted(True, '')
    rt.event({'node_id': 'w1', 'status': 'SUCCESS'})
    rt.done('SUCCEEDED', '')
    result = controller.get(run['id'])
    assert result['status'] == 'SUCCEEDED'
    if outcome in ('foreign', 'stale'):
        assert not result.get('measurements')
    else:
        item = result['measurements']['weigh']
        assert item['measurement_state'] == outcome
        assert item['weight_g'] == (31.37 if outcome == 'measured' else None)
