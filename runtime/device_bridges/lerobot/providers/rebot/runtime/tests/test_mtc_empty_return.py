import math
from types import SimpleNamespace
from threading import Event

import pytest
from mtc_empty_return import record_empty_home


def prepare(side):
    job = dict(assigned_side=side, held=False, job_id='active')
    status = {'raw': {side: [0.] * 6 + [7.]}}
    joints = {f'{side}_joint{i}': 0. for i in range(1, 7)}
    node = SimpleNamespace(stop_event=Event(), moving=False, recovery_required=False,
                           assert_scan_empty=lambda: None, state=lambda ready: (status, joints))
    return node, job, status, joints


@pytest.mark.parametrize('side', ['left', 'right'])
def test_measured_empty_home(side):
    node, job, _, _ = prepare(side)
    record_empty_home(node, job, side, 7.)
    assert job['empty_home'] == {'job_id': 'active', 'side': side}


@pytest.mark.parametrize('condition', ['arm', 'opened', 'nan', 'held', 'stop', 'busy', 'recovery', 'other', 'id'])
def test_incomplete_proof(condition):
    node, job, status, joints = prepare('left')
    if condition == 'arm':
        joints['left_joint2'] = math.radians(3.1)
    elif condition == 'nan':
        joints['left_joint4'] = math.nan
    elif condition == 'opened':
        status['raw']['left'][6] -= math.radians(5.1)
    elif condition == 'held':
        job['held'] = True
    elif condition == 'stop':
        node.stop_event.set()
    elif condition == 'busy':
        node.moving = True
    elif condition == 'recovery':
        node.recovery_required = True
    elif condition == 'other':
        job['assigned_side'] = 'right'
    elif condition == 'id':
        job.pop('job_id')
    record_empty_home(node, job, 'left', 7.)
    assert 'empty_home' not in job


def test_scene_attachment_does_not_grant_fallback():
    node, job, _, _ = prepare('right')
    def attached():
        raise RuntimeError('attached')
    node.assert_scan_empty = attached
    with pytest.raises(RuntimeError):
        record_empty_home(node, job, 'right', 7.)
    assert 'empty_home' not in job

@pytest.mark.parametrize('problem', ['stop','feedback','cleanup','busy','load','tracking','released','fault','none'])
@pytest.mark.parametrize('side', ['left','right'])
def test_pregrasp_return_requires_an_idle_owner(side,problem):
    from mtc_empty_return import require_empty_return
    node, _, state, _ = prepare(side)
    node.side = side
    if problem == 'stop':
        node.stop_event.set()
    if problem == 'busy':
        node.moving = True
    if problem == 'load':
        def loaded():
            raise RuntimeError('attachment')
        node.assert_scan_empty = loaded
    if problem == 'feedback':
        state['feedback_errors']={side:'stale'}
    if problem == 'tracking':
        state['tracking']={side:True}
    if problem == 'released':
        state['released_sides']=[side]
    if problem == 'fault':
        state['fault']='motor'
    if problem == 'cleanup':
        node.route_cleanup_token='pending'
    if problem == 'none':
        require_empty_return(node,side)
    else:
        with pytest.raises(RuntimeError):
            require_empty_return(node,side)
