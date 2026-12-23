"""A pre-HOLD idle ACK can survive a reader restart without claiming torque control."""
import json
import pytest
from test_idle_planning_gap import idle
from test_retained_read_gap import start, missing, gap
from test_link_recovery import node, sample, SIDES, sink
from rebot_vr_mock.link_recovery import LinkRecovery


@pytest.mark.parametrize('side', SIDES)
@pytest.mark.parametrize('case', ['same','new_pose','mixed_gap','changed_command','capturing','stale','new_session'])
def test_idle_ack_handoff(node,tmp_path,side,case,monkeypatch):
    n=start(node,tmp_path)
    monkeypatch.setattr(sink,"resolve_channels",lambda _: dict(n.channels))
    idle(n,case=='capturing')
    if case=='stale':
        seq,stamp,ids,snapshot=n.link.last_idle
        n.link.last_idle=seq,stamp-1,ids,snapshot
    if case=='changed_command':n.sessions['right'].target[0]+=.02
    if case=='new_session':
        seq,stamp,ids,snapshot=n.link.last_idle
        n.link.last_idle=seq,stamp,(),snapshot
    missing(n,side)
    if case=='mixed_gap':gap(n,side)
    state=json.loads((tmp_path/'motor-control-state.json').read_text())
    def active():
        return json.loads((tmp_path/'motor-hold-targets.json').read_text())['arms']
    assert not active()
    if case not in ('same','new_pose'):
        assert 'link_hold_checkpoint' not in state
        return
    packet=state['link_hold_checkpoint']
    for s in SIDES:
        assert packet['arms'][s]['target']==n.sessions[s].ack_target
        assert packet['arms'][s]['feedforward']==n.sessions[s].ack_feedforward
        assert packet['arms'][s]['gripper']==n.grippers[s].ack_target
        n.status_readers[s].mode=2
        for m in n.readers[s].motors:m.calls.clear()
    n.sessions.clear()
    n.grippers.clear()
    n.link=LinkRecovery()
    n.args.reconnect_fault=n.fault
    n.load_control_state()
    sample(n)
    assert not active()
    if case=='new_pose':n.readers[side].q[2]+=.03
    sample(n)
    if case=='new_pose':
        assert n.fault and not active()
    else:
        assert not n.fault and n.link.state['phase']=='handoff_prepared'
        for s in SIDES:
            assert active()[s]['arm']['target']==packet['arms'][s]['target']
            assert active()[s]['arm']['feedforward']==packet['arms'][s]['feedforward']
    assert not n.sessions and n.manual_enable and n.hold_requested
    assert not any(m.calls for r in n.readers.values() for m in r.motors)
