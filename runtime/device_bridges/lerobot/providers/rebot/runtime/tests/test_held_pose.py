import pytest
import numpy as np
from rebot_vr_mock import held_route_rebase as mod

def frames(model,q):
    result={}
    for side in ('left','right'):
        t=np.eye(4);t[0,3]=q[side+'_joint1'];result[side+'_tcp']=t
    return result

def stage(side='left',name='receiver_approach'):
    return dict(kind='motion',name=name,side=side,start={'left_joint1':0.,'right_joint1':.4},
                joint_names=[side+'_joint1'],positions=[[0.],[.5]],times=[0.,1.],
                holder='right',relative=np.eye(4).tolist())

def test_receiver_pose_follows_measured_donor_without_changing_contact_grasp():
    s=stage();q={'left_joint1':0.,'right_joint1':.4107}
    assert hasattr(mod,'pose_intent'), 'Missing EE pose intent extraction'
    intent=mod.pose_intent(s,None,frames=frames)
    result=mod.pose_target(intent,'right',np.eye(4),frames(None,q))
    assert abs(result[0,3]-.5107)<1e-10
    assert s['positions'][-1]==[.5]

def test_holder_pose_preserves_object_target_after_measured_transfer():
    s=stage('right','place_descend')
    assert hasattr(mod,'pose_intent'), 'Missing EE pose intent extraction'
    intent=mod.pose_intent(s,None,frames=frames)
    actual=np.eye(4);actual[0,3]=.012
    result=mod.pose_target(intent,'right',actual,frames(None,s['start']))
    assert abs((result@actual)[0,3]-.5)<1e-10

def test_pose_compensation_uses_retained_support_and_is_bounded():
    assert hasattr(mod,'compensated_pose'), 'Missing measured endpoint compensation'
    goal=np.eye(4);goal[0,3]=.5
    measured=goal.copy();measured[0,3]-=.0107
    cmd=mod.compensated_pose(goal,goal,measured)
    assert abs(cmd[0,3]-.5107)<1e-10
    import pytest
    measured[0,3]-=.1
    with pytest.raises(ValueError,match='correction'):
        mod.compensated_pose(goal,goal,measured)


def test_remaining_arm_paths_are_replanned_from_current_support_instead_of_replayed():
    s=stage('left','receiver_pre');q={'left_joint1':.02,'right_joint1':.4}
    calls=[]
    def plan(s,start,holder,relative,world):
        calls.append(dict(start));return [[start['left_joint1']],[.51]],[0.,1.]
    import inspect
    assert 'arm_plan' in inspect.signature(mod.rebase_remaining).parameters
    out=mod.rebase_remaining([s],q,'right',np.eye(4),None,[.5,0,0],5,[.0256]*3,frames=frames,arm_plan=plan)
    assert calls==[q]
    assert out[0]['positions']==[[.02],[.51]]
    assert s['positions'][0]==[0.]


@pytest.mark.parametrize('side', ['left', 'right'])
def test_receiver_open_uses_same_full_open_as_manual_gripper_not_cube_width(side):
    from rebot_vr_mock import bimanual_reorient as b
    assert hasattr(b,'receiver_open_positions'), 'Handover currently narrows full-open gripper to 119 degrees'
    from rebot_vr_mock.planning_gripper import trajectory_target,planning_gripper_target
    names=[f'{side}_gripper_joint{i}' for i in (1, 2)]
    target=trajectory_target(side,names,b.receiver_open_positions(side))
    assert target==pytest.approx(planning_gripper_target(True,True,True,False,False,side=side),abs=1e-12)


def test_offline_receiver_stage_collision_checks_the_full_open_geometry():
    from types import SimpleNamespace as N
    from reorient_planner import VirtualPlanner
    from rebot_vr_mock.bimanual_reorient import receiver_open_positions,finger_positions
    names=['left_gripper_joint1','left_gripper_joint2'];checked=[]
    planner=N(q=dict(zip(names,receiver_open_positions())),stages=[],holder='right',relative=np.eye(4),world=np.eye(4),contact_sides=['right'],publish_state=lambda:None)
    planner.validity=lambda q:checked.append(dict(q)) or True
    VirtualPlanner.fingers(planner,'left',.0256+.025,'receiver_open')
    assert np.allclose(planner.stages[-1]['positions'],[receiver_open_positions()]*16)
    assert len(checked)==16
    VirtualPlanner.fingers(planner,'left',.0256,'receiver_close')
    assert np.allclose(planner.stages[-1]['positions'][-1],finger_positions(.0256))


def test_small_goal_error_does_not_abort_when_old_command_bias_exceeds_step_cap():
    goal=np.eye(4);goal[0,3]=.5
    retained=goal.copy();retained[0,3]=.501
    measured=goal.copy();measured[0,3]=.4855
    corrected=mod.compensated_pose(goal,retained,measured)
    assert corrected[0,3]==pytest.approx(.515)
