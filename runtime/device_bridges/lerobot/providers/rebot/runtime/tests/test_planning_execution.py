import pytest
from rebot_vr_mock.planning_execution import validate_start, reached

def test_start_compares_live_command_not_sagged_measurement():
 names=['right_joint3']; held={'right_joint3':.3016984286}
 validate_start(names,[.3016984286],held)
 with pytest.raises(ValueError):validate_start(names,[.2496553510],held)
 with pytest.raises(ValueError):validate_start(names,[.3016984286],{})

def test_virtual_success_is_not_physical_arrival():
 names=['right_joint3'];goal=[.3016984286]
 assert not reached(names,goal,{'right_joint3':.3016984286},{'right_joint3':.2496553510},.01)
 assert reached(names,goal,{'right_joint3':.3016984286},{'right_joint3':.3000},.01)
 assert not reached(names,goal,{'right_joint3':.29},{'right_joint3':.30},.01)

def test_nonfinite_and_incomplete_feedback_never_complete():
 assert not reached(['j'],[0.],{'j':0.},{},.01)
 assert not reached(['j'],[0.],{'j':0.},{'j':float('nan')},.01)
 with pytest.raises(ValueError):validate_start(['j'],[float('nan')],{'j':0.})

def test_physical_config_routes_only_to_exact_start_feedback_proxy():
 from rebot_vr_mock.planning_execution import physical_execution_config
 original={'moveit_simple_controller_manager':{'controller_names':['left_arm_controller','right_arm_controller','left_gripper_controller'],'left_arm_controller':{'joints':['left_joint1']},'right_arm_controller':{'joints':['right_joint1']},'left_gripper_controller':{},'right_gripper_controller':{}},'trajectory_execution':{'allowed_start_tolerance':.05}}
 result=physical_execution_config(original)
 assert result['moveit_simple_controller_manager']['controller_names']==['physical_left_arm_controller','physical_left_gripper_controller','physical_right_arm_controller','physical_right_gripper_controller']
 assert result['trajectory_execution']['allowed_start_tolerance']==0.
 assert original['trajectory_execution']['allowed_start_tolerance']==.05

def test_three_degree_arrival_still_requires_final_command():
 import math
 limit=math.radians(3.)
 assert reached(['j'],[0.],{'j':0.},{'j':limit},limit)
 assert not reached(['j'],[0.],{'j':0.},{'j':math.radians(3.01)},limit)
 assert not reached(['j'],[0.],{'j':.001},{'j':0.},limit)
