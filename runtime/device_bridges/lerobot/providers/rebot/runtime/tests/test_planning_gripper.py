from rebot_vr_mock.gripper_width import open_position
import math
import pytest
from rebot_vr_mock.planning_gripper import planning_gripper_target

def test_open_close_use_native_limits():
 assert planning_gripper_target(True,True,True,False,False)==math.radians(270)
 assert planning_gripper_target(False,True,True,False,False)==0.
@pytest.mark.parametrize('planning,enabled,fault,hold',[(False,True,False,False),(True,False,False,False),(True,True,True,False),(True,True,False,True)])
def test_reject_without_healthy_planning_owner(planning,enabled,fault,hold):
 with pytest.raises(ValueError):planning_gripper_target(True,planning,enabled,fault,hold)

def test_rviz_coupled_open_half_closed():
 from rebot_vr_mock.planning_gripper import trajectory_target
 for side in ('left','right'):
  for ratio in (0.,.5,1.):
   raw=open_position(side)*ratio
   assert trajectory_target(side,[side+'_gripper_joint2',side+'_gripper_joint1'],[.05*ratio]*2)==pytest.approx(raw)

@pytest.mark.parametrize('positions',[[.0501,.0501],[.02,.03],[float('nan'),0.],[-.001,-.00143]])
def test_reject_incompatible_or_out_of_range_rviz_fingers(positions):
 from rebot_vr_mock.planning_gripper import trajectory_target
 with pytest.raises(ValueError):trajectory_target('left',['left_gripper_joint1','left_gripper_joint2'],positions)
