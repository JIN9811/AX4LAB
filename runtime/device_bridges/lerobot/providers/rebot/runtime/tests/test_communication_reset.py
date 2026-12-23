"""Real MotorSink + mock RS replies. A communication reset must emit no motor opcode."""
import json
from types import SimpleNamespace as NS
import pytest
from test_planning_feedback_restart import restart, node, no_output, sample, sink, MISSING, POSITION_TIMEOUT
from test_no_bulk_release import load, tick

HANDOFF = 'HOLD handoff required for running motors'


def inhibit(n):
    for reader in n.readers.values():
        for motor in reader.motors:
            motor.clear_error = lambda: pytest.fail('unexpected clear_error')
            motor.disable = lambda: pytest.fail('unexpected disable')
            motor.enable = lambda: pytest.fail('unexpected enable')
            motor.send_mit = lambda *args: pytest.fail('unexpected command')
    n.stopped_preflight = lambda *_: pytest.fail('unexpected hardware reset path')


@pytest.mark.parametrize("running", ["left", "right", "both"])
def test_healthy_reports_archive_timeout_even_if_control_is_unattached(node,tmp_path,running):
    n=restart(node,tmp_path)
    inhibit(n)
    for side,reader in n.status_readers.items():
        reader.mode=2 if running in (side,'both') else 0
    sample(n)
    assert not n.reset_communication(None, NS()).success
    assert n.fault=='left: '+MISSING
    sample(n)
    for _ in range(2):
        assert n.fault==HANDOFF and not n.first_fault_timing and not n.side_errors
        assert n.link.history['phase']=='feedback_restored'
        assert n.link.history['fault']=='left: '+MISSING
        assert n.link.history['side_errors']=={'left':POSITION_TIMEOUT}
        assert n.link.state['phase']=='handoff_required'
        result=n.reset_communication(None, NS())
        assert result.success and HANDOFF in result.message
        # Compatible old reset call must not fall back to a wire reset.
        result=n.reset_errors('left',None,NS())
        assert result.success and HANDOFF in result.message
        assert not n.manual_torque('both',NS(data=True),NS()).success
        no_output(n)
        state=json.loads((tmp_path/'motor-control-state.json').read_bytes())
        assert state['fault']==HANDOFF and not state['side_errors']
        assert state['last_link_recovery']==n.link.history
        assert not state.get('link_recovery_blocked')
        n.link=sink.LinkRecovery()
        n.load_control_state()
        n.prepare_feedback_restart()
        sample(n);sample(n)
    for reader in n.status_readers.values():reader.mode=0
    sample(n);sample(n)
    assert not n.fault and n.released_sides=={'left','right'}
    no_output(n)


@pytest.mark.parametrize('case',['save','mode','motor','stale','tracking','error','clock'])
def test_communication_reset_never_acknowledges_uncertain_feedback(node,tmp_path,case):
    n=restart(node,tmp_path)
    inhibit(n)
    n.status_readers['left'].mode=2
    if case=='save':
        def fail(**kwargs):raise OSError('disk unavailable')
        n.save_control_state=fail
    if case=='mode':n.status_readers['left'].mode=1
    if case=='stale':n.status_readers['left'].stale=True
    if case=='motor':n.status_readers['left'].flags=4
    sample(n);sample(n)
    if case=='tracking':n.tracking['left']=True
    if case=='error':n.feedback_errors['left']=POSITION_TIMEOUT
    if case=='clock':n.link.state['sampled_at']=0.
    assert not n.reset_communication(None,NS()).success
    assert n.fault
    if case in ('save','mode','motor','stale'):
        assert not n.link.history and n.fault=='left: '+MISSING
    no_output(n)


def test_planning_never_falls_through_to_real_reset_during_handoff():
    p=load('planning')
    s=dict(fault=HANDOFF,controller_running=True,pid=42,
           link_recovery=dict(phase='handoff_required',restored=True))
    m=p.Manager()
    m.owners=lambda:[42]
    m.container_running=lambda:True
    m.check_can=lambda owners:None
    m.state=lambda *_:s
    m.service=lambda *args:pytest.fail('unexpected service '+repr(args))
    with pytest.raises(RuntimeError,match='^'+HANDOFF+'$'):
        m._start()
    m.owners=lambda:[]
    m.one_shot=lambda *args:pytest.fail('unexpected one-shot')
    with pytest.raises(RuntimeError):
        m.reset_communication()


def test_explicit_link_reset_uses_next_frame_without_wait_or_hardware_fallback(node,tmp_path):
    n=restart(node,tmp_path)
    inhibit(n)
    n.status_readers['left'].mode=2
    sample(n)
    n.link.retry_at=float('inf')
    tick(n)
    assert n.reset_communication(None,NS()).success
    assert n.link.history['phase']=='feedback_restored'
    sample(n)
    assert n.link.streak==3 and n.link.state['restored']
    no_output(n)


def test_auto_start_does_not_hardware_reset_for_timeout(node,tmp_path):
    n=restart(node,tmp_path)
    inhibit(n)
    n.link=sink.LinkRecovery()
    n.args.startup_reset_if_off=True
    n.load_control_state()
    n.prepare_feedback_restart()
    assert n.link.reader_restart==n.fault
    n.status_readers['right'].mode=0
    sample(n);sample(n)
    assert not n.fault and n.link.history['phase']=='stopped'
    no_output(n)


@pytest.mark.parametrize('restart_reader', [False,True])
def test_later_external_release_of_one_then_both_requires_no_additional_motor_reset(node,tmp_path,restart_reader):
    # A separate, explicit torque request is simulated only, never made by transport recovery.
    n=restart(node,tmp_path)
    n.status_readers['left'].mode=2
    sample(n);sample(n)
    assert n.fault==HANDOFF
    for side in ('left','right'):
        assert n.manual_torque(side, NS(data=False), NS()).success
        n.status_readers[side].mode=0
        if restart_reader:
            n.link=sink.LinkRecovery()
            n.load_control_state()
            n.prepare_feedback_restart()
        sample(n)
        assert n.fault
        sample(n)
        if side=='left':
            assert n.fault==HANDOFF
            assert n.link.state['running']==dict(left=0,right=7)
    assert n.fault=='' and n.released_sides=={'left','right'}
    assert n.link.history['phase']=='stopped' and n.link.history['communication']['fault']=='left: '+MISSING
    assert not n.sessions and not n.grippers
    assert all(m.calls==[('disable',)] for r in n.readers.values() for m in r.motors)
    assert n.reset_communication(None,NS()).success


def test_unconfirmed_release_cannot_hide_behind_old_communication_success(node,tmp_path):
    n=restart(node,tmp_path)
    n.status_readers['left'].mode=2
    sample(n);sample(n)
    def fail(): raise TimeoutError('no OFF acknowledgement')
    n.readers['left'].motors[0].disable=fail
    assert not n.manual_torque('left',NS(data=False),NS()).success
    for status in n.status_readers.values():status.mode=0
    sample(n);sample(n)
    assert not n.reset_communication(None,NS()).success
    assert n.fault and n.off_unconfirmed=={'left'}
