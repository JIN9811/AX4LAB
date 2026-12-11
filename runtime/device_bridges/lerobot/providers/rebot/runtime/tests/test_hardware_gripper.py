import pytest
from rebot_vr_mock.hardware_gripper import Impedance,GripperSession,OPEN_POSITION
from rebot_vr_mock.hardware_hold import status_matches
from test_hardware_hold import Reader,stopped_status

def test_profile_limits_and_moving_holding_transition():
    i=Impedance()
    assert i.torque(4.,0.,0.,10.)==1.
    assert i.torque(4.,.01,1.,10.01)==3.5
    assert i.torque(0.,.01,0.,10.02)<0
    assert i.torque(0.,.01,0.,10.2)==pytest.approx(-.12)


def test_fresh_gripper_after_gap_restarts_derivative_history(monkeypatch):
    import rebot_vr_mock.hardware_gripper as module
    clock=[10.];monkeypatch.setattr(module.time,'monotonic',lambda:clock[0])
    r=Reader();g=GripperSession(r,stopped_status);g.start()
    clock[0]=10.01;g.tick(.3,10.005,lambda _:None,velocity=0.)
    clock[0]=10.25;g.tick(.3,10.24,lambda _:None,velocity=0.)
    assert g.ack_target==.3 and g.impedance.previous[-1]==10.25
    clock[0]=10.26;g.tick(.3,10.255,lambda _:None,velocity=0.)
    assert g.impedance.previous[-1]==10.26
    assert not any(c[0]=='disable' for c in r.motors[6].calls)
    count=len(r.motors[6].calls)
    clock[0]=10.5
    with pytest.raises(RuntimeError):g.tick(.3,10.26,lambda _:None,velocity=0.)
    assert len(r.motors[6].calls)==count

def test_gripper_enable_no_jump_release_measured_hold_and_stop(monkeypatch):
    import rebot_vr_mock.hardware_gripper as module
    clock=[10.];monkeypatch.setattr(module.time,'monotonic',lambda:clock[0])
    r=Reader();r.motors[6].robstride_get_param_f32_host_id=lambda *a:0.
    g=GripperSession(r,stopped_status);g.start()
    assert g.target==.3 and r.motors[6].calls[-1][1]==(0.,0.,0.,1.5,0.)
    clock[0]+=.01;g.tick(.3,clock[0],lambda _:OPEN_POSITION)
    assert g.target==OPEN_POSITION
    clock[0]+=.01;g.tick(.31,clock[0],lambda _:None)
    assert g.target==.31 and r.motors[6].calls[-1][1][-1]==0.
    g.stop();assert not any(c[0]=='disable' for c in r.motors[6].calls)
    assert g.touched
    assert all(not m.calls for m in r.motors[:6])

def test_motor7_feedback_required():
    cid=(2<<24)|(2<<22)|(7<<8)|0xfd
    assert status_matches(cid,10.01,10.,10.02,2)==7
    assert status_matches(cid,9.9,10.,10.02,2) is None

def test_hold_preserves_measured_closed_position_outside_command_limits():
    r=Reader();r.q[6]=-.102
    g=GripperSession(r,stopped_status);g.start()
    assert g.target==-.102
    assert r.motors[6].calls[-1][1][-1]==0.


def test_running_gripper_is_adopted_without_enable_or_zero_command():
    r=Reader();g=GripperSession(r,lambda ids,*args:{i:2 for i in ids})
    g.resume={'target':[r.q[6]],'measured':[r.q[6]]}
    g.start()
    assert g.touched and g.target==r.q[6]
    assert r.motors[6].calls==[]


@pytest.mark.parametrize('failure', [None, 'arm', 'velocity'])
def test_velocity_overlaps_arm_but_gripper_command_waits_for_both(failure):
    from concurrent.futures import ThreadPoolExecutor
    import threading
    import time
    r=Reader();g=GripperSession(r,stopped_status)
    g.touched=True;g.target=.3
    barrier=threading.Barrier(2,timeout=1.)
    completed=threading.Event()
    def velocity(*args):
        assert args==(0x701B,0xFD,100)
        barrier.wait()
        completed.set()
        if failure=='velocity':raise RuntimeError('velocity failed')
        return 0.
    def arm():
        barrier.wait()
        assert not r.motors[6].calls
        if failure=='arm':raise RuntimeError('arm failed')
    r.motors[6].robstride_get_param_f32_host_id=velocity
    with ThreadPoolExecutor(max_workers=1) as pool:
        if failure:
            with pytest.raises(RuntimeError,match=failure+' failed'):
                g.tick_with_arm(.3,time.monotonic(),lambda _:None,arm,pool)
        else:
            g.tick_with_arm(.3,time.monotonic(),lambda _:None,arm,pool)
    assert completed.is_set()
    assert bool(r.motors[6].calls)==(failure is None)


def test_inactive_gripper_still_runs_arm_without_velocity_poll():
    g=GripperSession(Reader(),stopped_status)
    calls=[]
    g.tick_with_arm(.3,0.,lambda _:None,lambda:calls.append('arm'),None)
    assert calls==['arm']


@pytest.mark.parametrize('refresh', ['fresh', 'slow', 'missing', 'invalid'])
def test_batch_delay_refreshes_feedback_once_before_gripper_control(monkeypatch, refresh):
    """99 ms batch + 8 ms control must not permanently fault a healthy gripper.

    Only fresh replacement feedback permits a command; a second slow/missing
    read still fails, without extending the 100 ms age limit.
    """
    from concurrent.futures import Future
    import rebot_vr_mock.hardware_gripper as module
    clock=[10.099354943];monkeypatch.setattr(module.time,'monotonic',lambda:clock[0])
    r=Reader();g=GripperSession(r,stopped_status);g.touched=True;g.target=.45
    reads=[];arms=[]
    def read():
        reads.append(clock[0]);clock[0]+=.099 if refresh=='slow' else .008
        if refresh=='missing':raise RuntimeError('position reply missing')
        return [0.]*6+[float('nan') if refresh=='invalid' else .45]
    def velocity(*args):
        clock[0]+=.0082823
        return 0.
    class Executor:
        def submit(self, fn, *args):
            f=Future();f.set_result(fn(*args));return f
    r.read=read;r.motors[6].robstride_get_param_f32_host_id=velocity
    if refresh=='fresh':
        g.tick_with_arm(.3,10.,lambda _:None,lambda:arms.append(True),Executor())
        assert g.ack_target==.45
        assert r.motors[6].calls[-1][1][-1]==0.  # Uses new .45 position, not old .3.
        assert g.feedback_refreshes==g.feedback_refreshes_recovered==1
    else:
        with pytest.raises((RuntimeError,ValueError)):
            g.tick_with_arm(.3,10.,lambda _:None,lambda:arms.append(True),Executor())
        assert not r.motors[6].calls
    assert len(reads)==1 and arms==[True]


def test_explicit_damping_and_caps_reach_motor_and_survive_hold(monkeypatch):
    from rebot_vr_mock.hardware_gripper import GripperControlConfig
    import rebot_vr_mock.hardware_gripper as module
    clock=[10.];monkeypatch.setattr(module.time,'monotonic',lambda:clock[0])
    cfg=GripperControlConfig(.8,4.,1.2)
    r=Reader();g=GripperSession(r,stopped_status,cfg);g.start()
    clock[0]+=.01;g.tick(.3,clock[0],lambda _:OPEN_POSITION,velocity=0.)
    assert r.motors[6].calls[-1][1]==(0.,0.,0.,.8,1.2)
    clock[0]+=.01;g.tick(.31,clock[0],lambda _:OPEN_POSITION,velocity=1.)
    assert r.motors[6].calls[-1][1][-1]==4.
    g.stop()
    assert g.impedance.config==cfg


@pytest.mark.parametrize('values',[(float('nan'),3.5,1.),(-1.,3.5,1.),(5.1,3.5,1.),(1.5,14.1,1.),(1.5,3.5,-1.)])
def test_invalid_physical_gripper_config(values):
    from rebot_vr_mock.hardware_gripper import GripperControlConfig
    with pytest.raises(ValueError):GripperControlConfig(*values)


@pytest.mark.parametrize('first_reply', ['missing', 'both_missing', 'wrong_mode', 'fault', 'stale'])
def test_gripper_retries_only_a_missing_ack_with_a_fresh_unchanged_command(monkeypatch, first_reply):
    from rebot_vr_mock.hardware_hold import MotorFault
    from rebot_vr_mock.rs_status import StatusTimeout
    import rebot_vr_mock.hardware_gripper as module

    clock = [10.18 if first_reply == 'stale' else 10.02]
    monkeypatch.setattr(module.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(module.time, 'time', lambda: 1000. + clock[0])
    reader = Reader()
    waits = []
    if first_reply == 'fault':
        problem = MotorFault(7, 16)
    else:
        problem = StatusTimeout('can1', (7,), 2, {7: 0} if first_reply == 'wrong_mode' else {})

    def observe(ids, stamp, mode, *, timeout_s):
        waits.append((ids, stamp, mode, timeout_s))
        clock[0] += timeout_s
        if len(waits) == 1 or first_reply == 'both_missing':
            raise problem
        return {7: 2}

    gripper = GripperSession(reader, observe)
    gripper.touched = True
    gripper.target = .4
    gripper.ack_target = .4
    acquired = 10.09 if first_reply == 'stale' else 10.
    if first_reply == 'missing':
        gripper.tick(.3, acquired, lambda _: .5, velocity=0.)
        commands = reader.motors[6].calls
        assert len(commands) == 2 and commands[0] == commands[1]
        assert waits[1][1] > waits[0][1]
        assert sum(wait[-1] for wait in waits) <= .08 + 1e-10
        assert gripper.ack_target == .5
        assert (gripper.ack_retries, gripper.ack_retries_recovered) == (1, 1)
    else:
        with pytest.raises(type(problem)):
            gripper.tick(.3, acquired, lambda _: .5, velocity=0.)
        attempts = 2 if first_reply == 'both_missing' else 1
        assert len(reader.motors[6].calls) == len(waits) == attempts
        assert gripper.ack_target == .4
        assert gripper.ack_retries == attempts - 1 and gripper.ack_retries_recovered == 0
