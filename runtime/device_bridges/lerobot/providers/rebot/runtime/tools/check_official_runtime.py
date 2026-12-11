"""Read-only comparison of live mock parameters against pinned Seeed config."""
import json
from pathlib import Path

import rclpy
from rcl_interfaces.srv import GetParameters
from rclpy.parameter import parameter_value_to_python
from rebot_vr_mock.moveit_config import load_moveit_config, load_ros2_controllers


def flatten(mapping, prefix=''):
    result = {}
    for key, value in mapping.items():
        name = f'{prefix}.{key}' if prefix else key
        if isinstance(value, dict):
            result.update(flatten(value, name))
        else:
            result[name] = value
    return result


def main():
    root = Path(__file__).resolve().parents[1]
    config = root / 'src/rebot_vr_mock/config/seeed'
    moveit = flatten(load_moveit_config(config))
    controllers = load_ros2_controllers(config)
    expected = {
        '/move_group': moveit | {'allow_trajectory_execution': False},
        '/pinocchio_pose_bridge': {
            key: value for key, value in moveit.items()
            if key.startswith(('robot_description_kinematics.', 'robot_description_planning.'))
        } | {'command_duration_s': .02},
        '/vr_supervisor': {'command_duration_s': .02},
        '/robot_state_publisher': {'publish_frequency': 100.0},
        '/controller_manager': {'update_rate': controllers['controller_manager']['ros__parameters']['update_rate']},
    }
    for side in ('left', 'right'):
        for part in ('arm', 'gripper'):
            name = f'{side}_{part}_controller'
            expected['/' + name] = flatten(controllers[name]['ros__parameters'])
    rclpy.init()
    node = rclpy.create_node('official_runtime_acceptance')
    actual = {}
    mismatches = []
    try:
        for target, parameters in expected.items():
            client = node.create_client(GetParameters, target + '/get_parameters')
            assert client.wait_for_service(timeout_sec=10), target + ' unavailable'
            future = client.call_async(GetParameters.Request(names=list(parameters)))
            rclpy.spin_until_future_complete(node, future, timeout_sec=10)
            assert future.done() and future.result() is not None, target + ' timed out'
            values = [parameter_value_to_python(value) for value in future.result().values]
            actual[target] = dict(zip(parameters, values))
            for key, value in parameters.items():
                if actual[target][key] != value:
                    mismatches.append({'node': target, 'parameter': key, 'expected': value,
                                       'actual': actual[target][key]})
            node.destroy_client(client)
        result = {'scope': 'mock only; read-only parameter inspection',
                  'parameters': actual, 'mismatches': mismatches}
        (root / 'evidence/official-runtime-parameters.json').write_text(json.dumps(result, indent=2) + '\n')
        assert not mismatches, json.dumps(mismatches, indent=2)
        print(f'PASS: {sum(map(len, actual.values()))} live parameters match pinned config and documented overrides')
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
