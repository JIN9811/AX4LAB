"""Read-only readiness contract for the existing physical planning launch."""

NODES = {'controller_manager', 'robot_state_publisher', 'move_group',
         'qm100t_scene', 'gripper_assets', 'cas_scale_scene', 'ax4lab_environment',
         'physical_planning_execution',
         'planning_error_recovery', 'rebot_teaching_store',
         'rebot_teaching_trajectory', 'mtc_repeat_prepare', 'mtc_state_repeat'}
SERVICES = {'/get_planning_scene', '/apply_planning_scene', '/planning/rearm',
            '/planning/recovery/status', '/teaching/save',
            '/teaching/trajectory/status', '/mtc_repeat/prepare'}
SERVICES |= {f'/{side}_{part}_controller/follow_joint_trajectory/_action/send_goal'
             for side in ('left', 'right') for part in ('arm', 'gripper')}
SERVICES |= {f'/physical_{side}_arm_controller/follow_joint_trajectory/_action/send_goal'
             for side in ('left', 'right')}
CONTROLLERS = {'joint_state_broadcaster', 'left_arm_controller',
               'right_arm_controller', 'left_gripper_controller', 'right_gripper_controller'}

# The physical launch runs gravity_feedforward.py --ipc-address, which does not
# create a ROS node. Its readiness is already acknowledged by the motor owner
# through the existing gravity_ready transition; do not require a phantom node.


def missing_components(nodes, services, controllers):
    missing = [f'node {name}' for name in sorted(NODES - set(nodes))]
    missing += [f'service {name}' for name in sorted(SERVICES - set(services))]
    missing += [f'controller {name} ({controllers.get(name, "missing")})'
                for name in sorted(CONTROLLERS) if controllers.get(name) != 'active']
    return missing
