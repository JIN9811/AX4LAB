import copy
import numpy as np
import pytest
from scale_replay import display_trajectory
from scale_replay import ScaleReplayMenu
from types import SimpleNamespace as NS
import threading


def route():
    return [dict(stage='approach',joint_names=['right_joint1'],
                 positions=[[.1],[.2]],start_joints={'left_joint1':.3,'right_joint1':.1}),
            dict(stage='lift',joint_names=['right_joint1'],
                 positions=[[.2],[.4]],start_joints={'left_joint1':.3,'right_joint1':.2})]


def test_display_preserves_radians_other_arm_and_order_across_segments():
    original=route();saved=copy.deepcopy(original);message=display_trajectory(original)
    assert original==saved
    assert message.trajectory_start.joint_state.name==['left_joint1','right_joint1']
    assert list(message.trajectory_start.joint_state.position)==[.3,.1]
    tr=message.trajectory[0].joint_trajectory
    assert tr.joint_names==['left_joint1','right_joint1']
    np.testing.assert_allclose([p.positions for p in tr.points],[[.3,.1],[.3,.2],[.3,.2],[.3,.4]])
    times=[p.time_from_start.sec+p.time_from_start.nanosec*1e-9 for p in tr.points]
    assert all(a<b for a,b in zip(times,times[1:]))


@pytest.mark.parametrize('problem',['nan','missing_joint','bad_width','empty','duplicate_joint'])
def test_incomplete_or_invalid_replay_is_rejected(problem):
    r=route()
    if problem=='nan':r[0]['positions'][0][0]=float('nan')
    elif problem=='missing_joint':del r[1]['start_joints']['left_joint1']
    elif problem=='bad_width':r[1]['positions'][0]=[.2,.4]
    elif problem=='empty':r=[]
    elif problem=='duplicate_joint':r[0]['joint_names']=['right_joint1','right_joint1']
    with pytest.raises(ValueError):display_trajectory(r)


def replay_node():
    messages=[]; logs=[]
    node=NS(lock=threading.RLock(),scale_replay_track=None,scale_mtc_replay=None,
            scale_replay_pub=NS(publish=lambda m:messages.append(m)),
            get_logger=lambda:NS(info=logs.append,error=logs.append,warning=logs.append))
    return node,messages,logs


def test_virtual_timer_advances_then_stops_without_motion_interface(monkeypatch):
    import scale_replay as module
    now=[100.]
    monkeypatch.setattr(module.time,'monotonic',lambda:now[0])
    node,messages,logs=replay_node()
    node.scale_replay_track=(display_trajectory(route()).trajectory[0].joint_trajectory,100.)
    for t in (100.,100.051,100.101,100.151,100.201):
        now[0]=t;ScaleReplayMenu.tick_scale_replay(node)
    assert len(messages)==4
    np.testing.assert_allclose([m.state.joint_state.position for m in messages],
                               [[.3,.1],[.3,.2],[.3,.2],[.3,.4]])
    assert all(not m.hide for m in messages)
    assert node.scale_replay_track is None


def test_virtual_menu_restarts_saved_route(monkeypatch,tmp_path):
    import json
    import scale_replay as module
    file=tmp_path/'route.json';file.write_text(json.dumps({'stages':route()}))
    monkeypatch.setattr(module,'REPLAY_FILE',file)
    monkeypatch.setattr(module.time,'monotonic',lambda:200.)
    node,messages,logs=replay_node()
    node.scale_replay_track=('previous',0.)
    ScaleReplayMenu.replay_scale_route(node,None)
    assert node.scale_replay_track[1]==200.
    ScaleReplayMenu.tick_scale_replay(node)
    np.testing.assert_allclose(messages[0].state.joint_state.position,[.3,.1])


@pytest.mark.parametrize('accepted',[True,False])
def test_real_menu_uses_existing_guarded_pick_place(accepted):
    node,messages,logs=replay_node();commands=[]
    node.scale_replay_track=('active animation',100.)
    node.command=lambda op:(commands.append(op) or accepted,'accepted' if accepted else 'busy')
    result=ScaleReplayMenu.pick_place_from_scale(node,None)
    assert commands==['pick_place']
    assert result[0] is accepted
    assert node.scale_replay_track is None
    assert messages[-1].hide
    assert logs[-1]==('accepted' if accepted else 'busy')
