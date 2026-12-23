"""MotorSink timing boundaries; all CAN devices are fixtures, never hardware."""
import threading
import time
import json
from types import SimpleNamespace
from test_no_bulk_release import node, assert_no_release


def test_blocked_state_publication_does_not_delay_motor_step(node):
    n=node;n.start_motors()
    entered=threading.Event();release=threading.Event()
    def blocked(_):
        entered.set();release.wait(.4)
    n.states=SimpleNamespace(publish=blocked)
    try:
        start=time.monotonic();n.tick();elapsed=time.monotonic()-start
        assert elapsed<.1
        assert entered.wait(.2)
        assert not n.fault
        assert all(s.ack_target is not None for s in n.sessions.values())
        assert_no_release(n)
    finally:release.set()


def test_right_sends_before_left_read_finishes(node):
    n=node;n.start_motors();sent=threading.Event();order=[]
    read=n.readers['left'].read
    def left_read():
        sent.wait(.2);order.append('left_read_done');return read()
    n.readers['left'].read=left_read
    motor=n.readers['right'].motors[0];send=motor.send_mit
    def right_send(*args):
        order.append('right_send');sent.set();return send(*args)
    motor.send_mit=right_send
    n.tick()
    assert order.index('right_send')<order.index('left_read_done')
    assert not n.fault
    assert_no_release(n)


def test_first_fault_phase_survives_subsequent_normal_ticks(node):
    n=node;n.start_motors();read=n.readers['left'].read
    def delayed():time.sleep(.12);return read()
    n.readers['left'].read=delayed;n.tick()
    assert n.fault
    snapshot=n.first_fault_timing['left']
    assert snapshot['arm']['read_ms']>=100
    assert snapshot['arm']['phase']=='arm_control'
    n.readers['left'].read=read;n.tick()
    assert n.first_fault_timing['left']==snapshot
    assert_no_release(n)


def test_shutdown_neutralizes_velocity_before_waiting_for_publication(node):
    n=node;n.start_motors()
    entered=threading.Event();release=threading.Event();neutralized=threading.Event()
    session=n.sessions['left'];session.ack_velocity=[.1]*6
    hold=session.hold_velocity
    def held():hold();neutralized.set()
    session.hold_velocity=held
    n.telemetry.submit('blocked',lambda:(entered.set(),release.wait(2)))
    assert entered.wait(.2)
    closing=threading.Thread(target=n.close);closing.start()
    try:
        assert neutralized.wait(.2)
        assert session.ack_velocity==[0.]*6
        assert_no_release(n)
    finally:release.set();closing.join(3)
    assert not closing.is_alive()


def test_final_status_waits_for_inflight_status_even_after_close_timeout(node,tmp_path):
    n=node;n.args.status_file=str(tmp_path/'status.json')
    entered=threading.Event();release=threading.Event();timed_out=threading.Event();closed=threading.Event()
    write=n.write_status
    def delayed_write(payload):
        if json.loads(payload)['controller_running']:
            entered.set();release.wait(2)
        write(payload)
    n.write_status=delayed_write
    original_close=n.telemetry.close
    def short_close(timeout=2.):
        result=original_close(None if timeout is None else .02)
        if not result:timed_out.set()
        return result
    n.telemetry.close=short_close
    n.report();assert entered.wait(.2);n.request_exit()
    def shutdown():n.close();n.report();closed.set()
    closing=threading.Thread(target=shutdown);closing.start()
    try:
        assert timed_out.wait(.2)
        assert not closed.wait(.05)
    finally:release.set();closing.join(3)
    assert closed.is_set()
    assert json.loads((tmp_path/'status.json').read_text())['controller_running'] is False
