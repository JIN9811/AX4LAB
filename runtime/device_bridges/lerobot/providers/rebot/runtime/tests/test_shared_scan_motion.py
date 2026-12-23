"""Shared observation contracts; no ROS node, camera or motor connections."""
import sys
from pathlib import Path
from types import SimpleNamespace as N
import numpy as np
import pytest
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
import object_scan_worker as objects
import grasp_search as specimens
from rebot_vr_mock import grasp_search as geometry


def test_both_scanners_keep_existing_plan_budget_and_workspace(tmp_path):
    s=object.__new__(objects.Scanner)
    s.planning_state=lambda:{'right_joint1':.25,'right_gripper_joint1':.02}
    target=np.eye(4)
    old=specimens.request(target)
    new=s.request({'side':'right','target':target.tolist()})
    assert new.allowed_planning_time==old.allowed_planning_time==4.
    assert new.num_planning_attempts==old.num_planning_attempts==2
    assert new.workspace_parameters==old.workspace_parameters
    assert new.goal_constraints[0].position_constraints[0].link_name=='right_tcp'
    assert list(new.start_state.joint_state.position)==[.25,.02]


def test_object_views_reuse_all_existing_height_roll_alternatives():
    common=getattr(geometry,'observation_candidates_at',None)
    assert callable(common),'Object and specimen scans need a shared geometric generator'
    region=geometry.Region(.4,0.,.2,.3)
    import hashlib
    poses=np.array([list(common([region.x,region.y,.035],v,size=region.size,yaw=region.yaw)) for v in range(5)])
    # Golden digest of all 120 original poses, saved before extraction.
    assert hashlib.sha256(np.round(poses,9).tobytes()).hexdigest()=='dea26239b1485afe05c8baf0c9a421f37fd37eeecaf01206cc91b3b9a53ae749'
    for view in range(5):
        old=list(geometry.observation_candidates(region,view))
        shared=list(common([region.x,region.y,.035],view,size=region.size,yaw=region.yaw))
        assert len(shared)==24
        np.testing.assert_allclose(shared,old,atol=1e-14)
    # An object center near the table edge isn't a user-edited 300mm ROI.
    assert len(list(common([.67,-.33,.035],0)))==24


def test_new_execution_uses_moveit_and_keeps_scan_reservation():
    from moveit_msgs.action import ExecuteTrajectory
    from moveit_msgs.msg import RobotTrajectory
    from trajectory_msgs.msg import JointTrajectoryPoint
    s=object.__new__(objects.Scanner)
    s.lease_token='scan-123';s.move=N();s.request=lambda c:specimens.request(np.eye(4))
    tr=RobotTrajectory();tr.joint_trajectory.joint_names=[f'right_joint{i}' for i in range(1,7)]
    tr.joint_trajectory.points=[JointTrajectoryPoint(positions=[0.]*6),JointTrajectoryPoint(positions=[.1]*6)]
    s.plan_observation=lambda candidate:tr
    # The API must exist before the new scanner is connected to a live session.
    prepare=getattr(s,'prepare_observation_goal',None)
    assert callable(prepare),'Direct FJT execution must be replaced with the shared MoveIt route'
    goal=prepare(np.eye(4),'right')
    assert isinstance(goal,ExecuteTrajectory.Goal)
    assert goal.trajectory.joint_trajectory.header.frame_id=='object-scan:scan-123'
    assert list(goal.controller_names)==['physical_right_arm_controller']
    assert list(goal.trajectory.joint_trajectory.points[-1].positions)==[.1]*6


def test_same_shared_settle_rejects_other_arm_movement():
    import importlib.util
    path=ROOT/'tools/scan_motion.py'
    assert path.exists(),'Shared move/settle/capture helper missing'
    spec=importlib.util.spec_from_file_location('scan_motion',path);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
    healthy={'enabled':True,'gravity_ready':True,'tracking':{'left':False,'right':False}}
    with pytest.raises(RuntimeError,match='Other arm'):
        m.wait_settled(lambda:(healthy,{'right_joint1':.03}),lambda:False,lambda dt:None,{'right_joint1':0.})


def test_cancel_after_planning_does_not_dispatch_execution():
    import scan_motion
    n=N(move=N(wait_for_server=lambda **k:True,send_goal_async=lambda g:pytest.fail('Execution sent after cancel')),
        prepare_observation_goal=lambda *a:None,stop_event=N(is_set=lambda:True))
    with pytest.raises(RuntimeError,match='Canceled'):
        scan_motion.execute(n,np.eye(4),{})


def test_common_runner_reports_failure_after_confirming_idle():
    import scan_motion
    result=N(status=6,result=N(error_code=N(val=-4)))
    future=N(done=lambda:True,result=lambda:result)
    goal=N(accepted=True,get_result_async=lambda:future)
    n=N(move=N(wait_for_server=lambda **k:True,send_goal_async=lambda g:None),
        await_future=lambda *a,**kw:goal,stop_event=N(is_set=lambda:False),
        log=lambda *a,**k:None,confirm_stopped=lambda other:None)
    with pytest.raises(RuntimeError,match='Physical observation move failed'):
        scan_motion.execute(n,np.eye(4),{},'right')
    assert n.goal is None and n.moving is False


def test_common_runner_checks_the_nonselected_arm():
    import scan_motion
    future=N(done=lambda:False)
    goal=N(accepted=True,get_result_async=lambda:future,cancel_goal_async=lambda:None)
    n=N(move=N(wait_for_server=lambda **k:True,send_goal_async=lambda g:None),
        await_future=lambda *a,**kw:goal,stop_event=N(is_set=lambda:False),
        state=lambda:({}, {'left_joint1':.03}),motion_poll=lambda t:None,log=lambda *a,**k:None)
    with pytest.raises(RuntimeError,match='arm movement'):
        scan_motion.execute(n,np.eye(4),{'left_joint1':0.},'right')


def test_handoff_waits_for_distinct_stationary_feedback(monkeypatch):
    import scan_motion
    clock = [0.]
    monkeypatch.setattr(scan_motion, 'time', N(monotonic=lambda: clock[0]))
    def poll(duration):
        clock[0] += duration
    def feedback():
        stamp = max(0., clock[0] - .2)
        return dict(enabled=True, gravity_ready=True, timestamp=stamp), {'left_joint1': 0.}
    scan_motion.wait_settled(feedback, lambda: False, poll, for_capture=False)
    assert .28 <= clock[0] < .4
    clock[0] = 0.
    scan_motion.wait_settled(feedback, lambda: False, poll)
    assert clock[0] >= .4
    with pytest.raises(RuntimeError, match='settle for handoff'):
        stale = feedback()
        scan_motion.wait_settled(lambda: stale, lambda: False, poll, for_capture=False)
