"""SDK/ROS boundaries are faked; exercise the actual runtime control lifecycle."""
import sys
import time
import types
from pathlib import Path
from unittest.mock import Mock
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

class Arm:
    dof_names=['left_s1']
    valid=True
    commands=None
    def is_physics_tensor_entity_valid(self):return self.valid
    def get_dof_positions(self):
        assert self.valid,'Physics tensor invalid'
        return types.SimpleNamespace(numpy=lambda:[[.2]])
    def get_dof_velocities(self):return types.SimpleNamespace(numpy=lambda:[[0.]])
    def set_dof_position_targets(self,values):self.commands=values

@pytest.fixture
def runtime(monkeypatch):
    action=types.ModuleType('control_msgs.action')
    action.FollowJointTrajectory=types.SimpleNamespace(Result=types.SimpleNamespace(SUCCESSFUL=0,PATH_TOLERANCE_VIOLATED=-4))
    monkeypatch.setitem(sys.modules,'control_msgs.action',action)
    msg=types.ModuleType('trajectory_msgs.msg');msg.JointTrajectoryPoint=Mock()
    monkeypatch.setitem(sys.modules,'trajectory_msgs.msg',msg)
    from runtime import Runtime
    r=Runtime.__new__(Runtime)
    r.arms={'left':Arm()};r.time=20.;r.last_step=time.monotonic()
    r.actual={'left_s1':.1};r.velocity={'left_s1':0.};r.target={'left_s1':.9}
    r.error=None;r.physics_pending=False;r.active={};r.reserved=set()
    r.timeline=types.SimpleNamespace(get_current_time=lambda:0.,is_playing=lambda:True)
    r.node=Mock();r.publish=Mock()
    return r

def test_stop_play_waits_for_valid_physics_then_holds_measured_pose(runtime):
    r=runtime;r.arms['left'].valid=False
    r.step(.01)
    assert r.error is None
    assert r.arms['left'].commands is None
    r.arms['left'].valid=True
    r.step(.01)
    assert r.error is None
    assert r.arms['left'].commands==[[.2]]  # never replay old .9 target
    assert r.time==pytest.approx(.01)  # timeline reset, not old action time
    assert not r.physics_pending

def test_stop_aborts_in_flight_goal_before_replay(runtime):
    r=runtime;r.active={'left_arm':{}}
    results=[]
    def finish(key,code,message):
        results.append(code);r.active.pop(key)
    r.finish=finish
    r.physics_stopped(None)
    assert results==[-4] and not r.active
    r.step(.01)
    assert r.arms['left'].commands==[[.2]]

def test_unrelated_control_fault_is_not_cleared_by_physics_recovery(runtime):
    r=runtime;r.error='Non-finite physics feedback'
    r.physics_pending=True
    r.step(.01)
    assert r.error=='Non-finite physics feedback'
    assert r.arms['left'].commands is None
