"""Real MoveGroup requests with simulated tracking bias; no ROS execution."""
from concurrent.futures import Future
from types import SimpleNamespace as N
import threading
from rebot_vr_mock.gripper_width import open_position
import numpy as np
import pytest
from moveit_msgs.msg import RobotState,RobotTrajectory
from trajectory_msgs.msg import JointTrajectoryPoint
from held_pose_motion import HeldPoseMotion


def ready(value):
    f=Future();f.set_result(value);return f


def rig(monkeypatch,failure=False):
    import held_pose_motion as mod
    held={'left_joint1':0.,'right_joint1':.4};goals=[];sent=[]
    def frames(model,q):
        d={}
        for side in ('left','right'):
            t=np.eye(4);t[0,3]=q[side+'_joint1'];d[side+'_tcp']=t
        return d
    monkeypatch.setattr(mod,'fk',frames)
    def state():
        s=RobotState();s.joint_state.name=list(held);s.joint_state.position=list(held.values());return s
    def measured(*a):
        return {'raw':{'left':[0.]*6+[open_position('left')]}},{'left_joint1':held['left_joint1']-.0107,'right_joint1':.4107}
    def plan(goal):
        goals.append(goal);req=goal.request
        if req.goal_constraints[0].joint_constraints:target=req.goal_constraints[0].joint_constraints[0].position
        else:target=req.goal_constraints[0].position_constraints[0].constraint_region.primitive_poses[0].position.x
        tr=RobotTrajectory();tr.joint_trajectory.joint_names=['left_joint1']
        tr.joint_trajectory.points=[JointTrajectoryPoint(positions=[held['left_joint1']]),JointTrajectoryPoint(positions=[target])]
        result=N(status=4,result=N(error_code=N(val=-1 if failure else 1),planned_trajectory=tr))
        return ready(N(accepted=True,get_result_async=lambda:ready(result),cancel_goal_async=lambda:None))
    def execute(tr,*,check=None):
        if check:check()
        sent.append(tr);held['left_joint1']=tr.joint_trajectory.points[-1].positions[0]
    ops=HeldPoseMotion();ops.holder='right';ops.relative=np.eye(4);ops.scene_state=state
    ops.n=N(model=None,route_side=lambda s:None,pick_check=measured,state=measured,route_lease_token='lease',
             log=lambda *a,**k:None,pick_run_trajectory=execute,stop_event=threading.Event(),
             move=N(wait_for_server=lambda **k:True,send_goal_async=plan),await_future=lambda f,*a,**k:f.result())
    stage=dict(name='receiver_approach',side='left',pose_intent={'kind':'receiver','object_tcp':np.eye(4).tolist()})
    stage['pose_intent']['object_tcp'][0][3]=.1
    return ops,stage,held,goals,sent


def test_measured_receiver_error_is_corrected_by_pose_replanning_not_support_reset(monkeypatch):
    ops,stage,held,goals,sent=rig(monkeypatch)
    ops.move(stage)
    assert len(goals)==len(sent)==2
    assert all(g.planning_options.plan_only for g in goals)
    assert list(goals[0].request.start_state.joint_state.position)==[0.,.4]
    assert goals[1].request.start_state.joint_state.position[0]==pytest.approx(.5107)
    assert held['left_joint1']==pytest.approx(.5214)
    assert held['right_joint1']==.4
    assert all(tr.joint_trajectory.header.frame_id=='object-scan:lease' for tr in sent)
    assert ops.expected==held


def test_failed_pose_plan_sends_no_trajectory_or_support_reset(monkeypatch):
    ops,stage,held,goals,sent=rig(monkeypatch,True)
    with pytest.raises(RuntimeError,match='collision-checked'):ops.move(stage)
    assert not sent and held=={'left_joint1':0.,'right_joint1':.4}


def test_official_home_keeps_joint_goal_instead_of_ambiguous_home_tcp(monkeypatch):
    ops,stage,held,goals,sent=rig(monkeypatch)
    stage.update(name='left_home',pose_intent={'kind':'home','joints':{'left_joint1':0.}})
    ops.move(stage)
    assert goals[0].request.goal_constraints[0].joint_constraints[0].position==0.


@pytest.mark.parametrize('name',['receiver_pre','receiver_approach'])
def test_receiver_never_enters_with_partly_closed_gripper(monkeypatch,name):
    ops,stage,held,goals,sent=rig(monkeypatch)
    stage['name']=name
    ops.n.pick_check=lambda:({'raw':{'left':[0.]*6+[np.deg2rad(119)]}}, {})
    with pytest.raises(RuntimeError,match='Receiver gripper must remain fully open'):ops.move(stage)
    assert not sent and not goals


def test_receiver_open_check_is_passed_to_running_execution(monkeypatch):
    ops,stage,held,goals,sent=rig(monkeypatch)
    def execute(tr,*,check=None):
        assert check is not None
        check()
        ops.n.pick_check=lambda:({'raw':{'left':[0.]*6+[np.deg2rad(119)]}}, {})
        check()
    ops.n.pick_run_trajectory=execute
    with pytest.raises(RuntimeError,match='Receiver gripper must remain fully open'):ops.move(stage)


def test_invalid_smoothed_path_is_replanned_before_any_execution(monkeypatch):
    import held_pose_motion as mod
    ops,stage,held,goals,sent=rig(monkeypatch)
    assert hasattr(mod.moveit_motion,'InvalidMotionPlan')
    original=mod.moveit_motion.plan_trajectory;calls=[]
    def plan(node,goal):
        calls.append(len(sent))
        if len(calls)==1:raise mod.moveit_motion.InvalidMotionPlan('new collision')
        return original(node,goal)
    monkeypatch.setattr(mod.moveit_motion,'plan_trajectory',plan)
    ops.move(stage)
    assert calls[:2]==[0,0]
    assert len(sent)==2
