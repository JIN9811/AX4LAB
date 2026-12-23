"""Common MoveIt transaction, exercising real wrappers with external action doubles."""
from concurrent.futures import Future
from types import SimpleNamespace as N
import threading
import numpy as np
import pytest
from moveit_msgs.action import MoveGroup,ExecuteTrajectory
from moveit_msgs.msg import RobotTrajectory
from trajectory_msgs.msg import JointTrajectoryPoint
from grasp_pick import PickMixin
import scan_motion


def ready(value):
    f=Future();f.set_result(value);return f


def rig(outcome=1,terminal=True):
    events=[];result=N(status=4 if outcome==1 else 6,result=N(error_code=N(val=outcome)))
    future=ready(result) if terminal else Future()
    handle=N(accepted=True,get_result_async=lambda:future,cancel_goal_async=lambda:(events.append('cancel') or ready(None)))
    client=N(wait_for_server=lambda **k:True,send_goal_async=lambda goal:(events.append(goal) or ready(handle)))
    n=N(move=client,pick_execute=client,pick_right={'right_joint1':.2},stop_event=threading.Event(),
        moving=False,goal=None,await_future=lambda f,*a,**k:f.result(),
        state=lambda:({'fault':''},{'right_joint1':.2}),pick_check=lambda:events.append('pick_check'),
        log=lambda *a,**k:events.append(('log',a,k)),confirm_stopped=lambda other:events.append('idle'),
        settle=lambda other:events.append('settle'))
    tr=RobotTrajectory();tr.joint_trajectory.joint_names=['left_joint1'];tr.joint_trajectory.header.frame_id='object-scan:retained-token'
    tr.joint_trajectory.points=[JointTrajectoryPoint(positions=[.1]),JointTrajectoryPoint(positions=[.2])]
    return n,tr,events,future


@pytest.mark.parametrize('kind',['pose','trajectory'])
def test_both_moveit_inputs_use_the_common_transaction(monkeypatch,kind):
    import moveit_motion
    # The common transaction is the dependency under test: wrappers must route
    # a real MoveIt goal through it without changing the checked payload.
    calls=[];monkeypatch.setattr(moveit_motion,'run_action',lambda *a,**kw:calls.append((a,kw)))
    n,tr,events,_=rig()
    if kind=='pose':scan_motion.execute(n,np.eye(4),n.pick_right,'left')
    else:PickMixin.pick_run_trajectory(n,tr)
    assert len(calls)==1
    args,kw=calls[0];goal=args[2]
    if kind=='pose':
        assert isinstance(goal,MoveGroup.Goal)
        assert goal.request.group_name=='left_arm'
        assert not goal.planning_options.plan_only
    else:
        assert isinstance(goal,ExecuteTrajectory.Goal)
        assert goal.trajectory==tr
        assert goal.trajectory.joint_trajectory.header.frame_id=='object-scan:retained-token'


@pytest.mark.parametrize('kind',['pose','trajectory'])
def test_failure_cancels_pending_motion_for_both_inputs(kind):
    n,tr,events,_=rig(terminal=False)
    def failed(*a):
        if n.moving:raise RuntimeError('motor feedback unavailable')
        return {},{}
    n.pick_check=failed;n.state=failed
    with pytest.raises(RuntimeError,match='feedback'):
        if kind=='pose':scan_motion.execute(n,np.eye(4),n.pick_right)
        else:PickMixin.pick_run_trajectory(n,tr)
    assert 'cancel' in events
    # Cancellation was requested, not acknowledged as idle. Do not claim stopped.
    assert n.moving and n.goal is not None


@pytest.mark.parametrize('kind',['pose','trajectory'])
def test_terminal_failure_confirms_idle_without_latching_a_new_global_hold(kind):
    n,tr,events,_=rig(outcome=-4)
    with pytest.raises(RuntimeError):
        if kind=='pose':scan_motion.execute(n,np.eye(4),n.pick_right)
        else:PickMixin.pick_run_trajectory(n,tr)
    assert 'idle' in events and 'settle' not in events
    assert not n.moving and n.goal is None


@pytest.mark.parametrize('kind',['pose','trajectory'])
def test_rejection_does_not_leave_a_phantom_active_motion(kind):
    n,tr,events,_=rig();n.await_future=lambda *a,**k:N(accepted=False)
    with pytest.raises(RuntimeError):
        if kind=='pose':scan_motion.execute(n,np.eye(4),n.pick_right)
        else:PickMixin.pick_run_trajectory(n,tr)
    assert not n.moving and n.goal is None


def test_successful_checked_trajectory_keeps_settle_after_idle():
    n,tr,events,_=rig();PickMixin.pick_run_trajectory(n,tr)
    assert events.index('idle')<events.index('settle')
    assert not n.moving and n.goal is None


def test_transfer_can_use_saved_rviz_scaling_without_changing_other_requests(tmp_path):
    import moveit_motion

    config = tmp_path / 'grasp-search.rviz'
    config.write_text('\n'.join((
        'Visualization Manager:',
        '  Displays:',
        '  - Class: moveit_rviz_plugin/MotionPlanning',
        '    Velocity_Scaling_Factor: 0.37',
        '    Acceleration_Scaling_Factor: 0.83',
    )))
    scaling = moveit_motion.rviz_planning_scaling(config)
    configured = moveit_motion.request(np.eye(4), scaling=scaling)
    default = moveit_motion.request(np.eye(4))

    assert (configured.max_velocity_scaling_factor, configured.max_acceleration_scaling_factor) == (.37, .83)
    assert (default.max_velocity_scaling_factor, default.max_acceleration_scaling_factor) == (.15, .15)


def test_trajectory_dwell_depends_on_capture_not_task_or_phase():
    n,tr,events,_=rig()
    n.phase='CUSTOM_STAGE'
    n.settle_handoff=lambda other:events.append('handoff')
    PickMixin.pick_run_trajectory(n,tr)
    assert events.index('idle') < events.index('handoff') and 'settle' not in events
    PickMixin.pick_run_trajectory(n,tr,for_capture=True)
    assert events.count('settle') == events.count('handoff') == 1
