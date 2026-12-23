"""Session teardown and one-shot controls, without touching real CAN hardware."""
import fcntl
from types import SimpleNamespace as NS
import pytest
from test_no_bulk_release import node, sink, assert_no_release


def test_exit_blocks_further_setpoints_and_closes_without_release(node):
    node.start_motors()
    before=[len(m.calls) for r in node.readers.values() for m in r.motors]
    node.request_exit()
    node.tick()
    node.close()
    assert node.exit_requested
    assert [len(m.calls) for r in node.readers.values() for m in r.motors]==before
    assert_no_release(node)


def test_explicit_off_and_fault_survive_transport_restart(node,tmp_path):
    node.args.state_file=str(tmp_path/'motor-state.json')
    assert node.manual_torque('both',NS(data=False),NS()).success
    node.record_fault(RuntimeError('test fault'),'left')
    node.released_sides.clear();node.fault='';node.side_errors={}
    node.load_control_state()
    assert node.released_sides=={'left','right'}
    assert node.fault=='left: test fault'
    assert not node.manual_torque('both',NS(data=True),NS()).success


def test_exclusive_can_lock_rejects_second_controller(tmp_path):
    from rebot_vr_mock.motor_lifecycle import can_ownership
    path=tmp_path/'can.lock'
    with can_ownership(path):
        with pytest.raises(RuntimeError,match='CAN'):
            with can_ownership(path):pytest.fail('second owner acquired the bus')
    with can_ownership(path):pass


def test_session_liveness_uses_lock_not_stale_file(tmp_path):
    from rebot_vr_mock.motor_lifecycle import session_running
    path=tmp_path/'session.lock'
    path.touch()
    assert not session_running(path)
    with path.open('r') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        assert session_running(path)
    assert not session_running(path)


def test_one_shot_opens_runs_once_and_closes_even_on_failure(monkeypatch):
    events=[]
    class FakeNode:
        def __init__(self,args):events.append('open');self.args=args
        def manual_torque(self,side,req,res):
            events.append((side,req.data));res.success=False;res.message='no ack';return res
        def close(self):events.append('close')
        def destroy_node(self):events.append('destroy')
    monkeypatch.setattr(sink,'MotorSink',FakeNode)
    with pytest.raises(RuntimeError,match='no ack'):
        sink.one_shot(NS(command='torque-on',arm='left'))
    assert events==['open',('left',True),'close','destroy']


@pytest.mark.parametrize('reason',['sigint','session_exit'])
def test_main_exits_and_releases_can_lock_with_active_motors(monkeypatch,tmp_path,reason):
    from rebot_vr_mock.motor_lifecycle import can_ownership
    import signal,sys
    events=[];handlers={};live=[True]
    lock=tmp_path/'can.lock'
    class FakeNode:
        exit_requested=False
        def __init__(self,args):self.sessions={'left':object()};self.released_sides=set()
        def request_exit(self):self.exit_requested=True
        def close(self):events.append('close')
        def report(self):events.append('report')
        def destroy_node(self):events.append('destroy')
    def spin_once(*a,**kw):
        if reason=='sigint':handlers[signal.SIGINT]()
        else:live[0]=False
    monkeypatch.setattr(sink,'MotorSink',FakeNode)
    monkeypatch.setattr(sink,'session_running',lambda p:live[0])
    monkeypatch.setattr(sink.signal,'signal',lambda sig,handler:handlers.update({sig:handler}))
    for name,fn in {'init':lambda **kw:None,'ok':lambda:True,'shutdown':lambda:None,'spin_once':spin_once}.items():
        monkeypatch.setattr(sink.rclpy,name,fn)
    monkeypatch.setenv('ROS_DOMAIN_ID','73')
    monkeypatch.setattr(sys,'argv',['hardware_sink','--drive','--can-lock',str(lock),'--session-lock',str(tmp_path/'session.lock')])
    sink.main()
    assert events==['close','report','destroy']
    with can_ownership(lock):pass


def test_one_shot_reset_preserves_off_authorization_between_commands(node,tmp_path):
    from test_manual_torque import prepare_reset
    node.args.state_file=str(tmp_path/'motor-state.json')
    prepare_reset(node)
    assert node.manual_torque('both',NS(data=False),NS()).success
    node.released_sides.clear();node.load_control_state()
    assert node.reset_errors('both',NS(),NS()).success
    assert not any(('enable',) in m.calls for r in node.readers.values() for m in r.motors)
