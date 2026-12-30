"""Offline force service and parallel pickup cancellation tests."""
from concurrent.futures import Future, ThreadPoolExecutor
import json
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace as NS

import pytest

pytest.importorskip('rclpy')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))

from planning_force import ForceExecution
from rebot_tasks.contact import DEFAULTS, STROKE


def controller():
    node = NS(lock=threading.RLock(), group=None,
              create_subscription=lambda *a, **kw: None, create_service=lambda *a, **kw: None,
              scan_lease=NS(allows=lambda *a: True), ready=lambda frame: True,
              reserved=set(), gripper_reserved=set(), active={'right': False},
              replay=NS(busy=False), replay_validating=False, output={'force_control_version': 1},
              held={}, recovery_frames={}, planning_cancel_ids={})
    return ForceExecution(node, lambda *a: None)


def start(force):
    grid = [[[0.] * 6] * 2] * 2
    request = dict(op='start', token='test', params=dict(DEFAULTS[STROKE], operation='run'),
                   kind=STROKE, grid=grid, projection=grid)
    arg = NS(value=NS(string_value=json.dumps(request)))
    return force.request(NS(parameters=[arg]), NS()).results[0]


def feedback(force, side, stamp):
    sample = dict(stamp=stamp, position_rad=[0.] * 6, speed_rad_s=[0.] * 6,
                  torque_nm=[0.] * 6, gravity_nm=[0.] * 6)
    force.feedback(NS(data=json.dumps({side: sample})))


def test_tare_waits_for_own_arm_then_keeps_servo_freshness(monkeypatch):
    force = controller()
    clock = NS(now=100.)
    monkeypatch.setattr('planning_force.time', NS(time=lambda: clock.now, monotonic=time.monotonic))
    feedback(force, 'right', 99.)
    waiting = threading.Event()
    original = force.feedback_ready.wait_for

    def signal_wait(predicate, timeout):
        waiting.set()
        return original(predicate, timeout)

    monkeypatch.setattr(force.feedback_ready, 'wait_for', signal_wait)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(start, force)
        assert waiting.wait(1)
        feedback(force, 'left', 100.)
        assert not pending.done() and not force.n.active['right'] and force.tick() == {}
        feedback(force, 'right', 100.)
        assert pending.result(timeout=1).successful
    assert force.loop.last == 100.
    feedback(force, 'right', 99.5)
    feedback(force, 'left', 100.)
    assert force.tick()['right']['stamp'] == 100.
    clock.now += .101
    assert force.tick() == {}
    assert force.result['reason'] == 'Stale joint torque feedback'
    assert not force.n.reserved and not force.n.active['right']


def test_no_new_sample_never_arms_controller():
    force = controller()
    feedback(force, 'right', time.time() - .01)
    result = start(force)
    assert not result.successful and 'Stale joint torque feedback' in result.reason
    assert force.loop is None and not force.n.reserved and not force.n.active['right']


@pytest.mark.parametrize('already_failed', [False, True])
def test_parallel_failure_interrupts_only_its_pickup(monkeypatch, already_failed):
    import mtc_printer_pick as pickup
    contact = Future()
    stop = threading.Event()
    failure = RuntimeError('Stale joint torque feedback')
    if already_failed:
        contact.set_exception(failure)

    def solve(view, phase):
        assert not already_failed and phase == 'printer_pick_home'
        assert not view.stop_event.is_set()
        contact.set_exception(failure)
        assert view.stop_event.is_set()
        raise InterruptedError('Native pick planning canceled')

    monkeypatch.setattr(pickup, 'plan_segments', solve)
    with pytest.raises(RuntimeError) as caught:
        pickup._pickup_segments(NS(stop_event=stop), stop, contact)
    assert caught.value is failure and not stop.is_set()


@pytest.mark.parametrize('change', ['none','pose','bed','settings','world'])
def test_prepare_during_observation_and_consume_once(change,monkeypatch):
    import contact_preparation as prep
    from rebot_tasks.contact_examples import bed_clear
    callbacks = {}
    node = NS(create_subscription=lambda kind,name,cb,*a,**kw:callbacks.update({name:cb}),
              log=lambda *a,**kw:None)
    manager=prep.ContactPreparation(node,None)
    p=bed_clear('right')['root']['params']
    target={f'right_joint{i}':.01*i for i in range(1,7)}
    scene=NS(world=1,allowed_collision_matrix=[],robot_state=NS(attached_collision_objects=[]))
    layout=dict(revision=1,bed_revision=2)
    prepared=threading.Event()
    packet=object()
    def prepare(future,params,joints):
        future.set_result((layout,joints,scene,(1.,1.),[],packet))
        prepared.set()
    monkeypatch.setattr(manager,'prepare',prepare)
    monkeypatch.setattr(prep,'rviz_planning_scaling',lambda:(1.,1.))
    monkeypatch.setattr(prep,'environment_snapshot',lambda value:value.world)
    callbacks['/grasp_search/contact_hint'](NS(data=json.dumps(p)))
    callbacks['/planning/trajectory_endpoint'](NS(name=list(target),position=list(target.values())))
    assert prepared.wait(1.)
    args=(dict(p,pitch_deg=54.) if change=='settings' else p,
          dict(target,right_joint1=.5) if change=='pose' else target,
          dict(layout,bed_revision=3) if change=='bed' else layout,
          NS(world=2) if change=='world' else scene)
    assert manager.take(*args) is (packet if change=='none' else None)
    assert manager.take(p,target,layout,scene) is None
