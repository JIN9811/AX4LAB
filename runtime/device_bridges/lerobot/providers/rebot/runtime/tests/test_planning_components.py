import planning_components as components

NODES={'controller_manager','robot_state_publisher','move_group','qm100t_scene','gripper_assets','cas_scale_scene','ax4lab_environment','rebot_gravity_feedforward','physical_planning_execution','planning_error_recovery','rebot_teaching_store','rebot_teaching_trajectory','mtc_repeat_prepare','mtc_state_repeat'}
SERVICES={'/get_planning_scene','/apply_planning_scene','/planning/rearm','/planning/recovery/status','/teaching/save','/teaching/trajectory/status','/mtc_repeat/prepare'}
SERVICES|={f'/{side}_{part}_controller/follow_joint_trajectory/_action/send_goal' for side in ('left','right') for part in ('arm','gripper')}
SERVICES|={f'/physical_{side}_arm_controller/follow_joint_trajectory/_action/send_goal' for side in ('left','right')}
CONTROLLERS={'joint_state_broadcaster':'active','left_arm_controller':'active','right_arm_controller':'active','left_gripper_controller':'active','right_gripper_controller':'active'}

def test_all_real_components_and_controllers_are_required_without_serial_values():
 assert components.missing_components(NODES,SERVICES,CONTROLLERS)==[]

def test_gripper_actions_scene_bridge_and_inactive_controller_are_not_ready():
 missing=components.missing_components(NODES-{'ax4lab_environment'},SERVICES-{'/right_gripper_controller/follow_joint_trajectory/_action/send_goal'},dict(CONTROLLERS,left_arm_controller='inactive'))
 assert len(missing)==3
 assert 'node ax4lab_environment' in missing
 assert 'controller left_arm_controller (inactive)' in missing
 assert 'service /right_gripper_controller/follow_joint_trajectory/_action/send_goal' in missing


def test_physical_launch_ipc_gravity_does_not_require_a_ros_node():
 # --ipc-address runs GravityServer without constructing GravityPublisher.
 # The motor owner's existing gravity_ready acknowledgement verifies that path.
 assert components.missing_components(NODES-{'rebot_gravity_feedforward'},SERVICES,CONTROLLERS)==[]
