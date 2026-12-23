#!/usr/bin/env python3
"""Read an existing /move_group configuration; never launch or execute motion.

Run in the already selected planning ROS domain and write the file in the new
console runtime directory. Mount the original warehouse directory read-only and
pass its container path with --warehouse-path.
"""
import argparse
import os
from pathlib import Path
import time

def planner_parameter_name(name):
    return name.startswith(('robot_description', 'ompl.', 'planning_recovery_')) or name in {
        'planning_pipelines', 'default_planning_pipeline',
        'planning_physical_execution', 'planning_home_contact_tolerance_m',
        'planning_transit_clearance_m', 'planning_clearance_transition_rad', 'planning_clearance_transition_m'}


def read_parameter_values(names, query):
    """Keep initialized values when rclcpp rejects an unset optional parameter."""
    if not names:
        return {}
    values = query(names)
    if len(values) == len(names):
        return dict(zip(names, values))
    if values:
        raise RuntimeError('MoveIt parameter response length does not match request')
    # A declared-but-uninitialized parameter makes rclcpp return no values
    # for the whole batch. Split that batch until only the unset names remain.
    if len(names) == 1:
        return {}
    midpoint = len(names) // 2
    return {**read_parameter_values(names[:midpoint], query),
            **read_parameter_values(names[midpoint:], query)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True)
    parser.add_argument('--node-name', default='bt_console')
    parser.add_argument('--warehouse-path', default='/warehouse/moveit.sqlite3')
    parser.add_argument('--trajectory-directory', default='/workspace/.runtime/teaching-trajectories')
    parser.add_argument('--move-group', default='/move_group')
    args = parser.parse_args()
    if not os.environ.get('ROS_DOMAIN_ID'):
        parser.error('set ROS_DOMAIN_ID explicitly for the existing planning session')
    import rclpy
    from rclpy.parameter import parameter_value_to_python
    from rclpy.parameter_client import AsyncParameterClient
    import yaml
    rclpy.init()
    node = rclpy.create_node('bt_console_parameter_reader')
    client = AsyncParameterClient(node, args.move_group)

    def wait(future):
        end = time.monotonic() + 10
        while not future.done() and time.monotonic() < end:
            rclpy.spin_once(node, timeout_sec=.05)
        if not future.done():
            raise RuntimeError('Read-only move_group parameter request timed out')
        return future.result()

    try:
        if not client.wait_for_services(timeout_sec=10):
            raise RuntimeError('Existing move_group parameter services unavailable')
        listed = wait(client.list_parameters([], depth=0)).result.names
        names = sorted(n for n in listed if planner_parameter_name(n))
        values = read_parameter_values(names, lambda batch: wait(client.get_parameters(batch)).values)
        params = {n: parameter_value_to_python(v) for n, v in values.items() if v.type != 0}
        # ROS YAML cannot infer an empty array type; omitted arrays use the
        # existing planner defaults rather than failing node startup as NOT_SET.
        params = {n: v for n, v in params.items() if v != []}
        if not params.get('robot_description') or not params.get('robot_description_semantic'):
            raise RuntimeError('Existing session has no complete robot model; refusing config')
        params.update(mode='planning', action_name='/bt_console/execute_tree',
                      warehouse_plugin='warehouse_ros_sqlite::DatabaseConnection',
                      warehouse_host=args.warehouse_path, warehouse_port=0,
                      teaching_trajectory_directory=args.trajectory_directory,
                      tick_frequency=50, groot2_port=1687)
        path = Path(args.output)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + '.tmp')
        temporary.write_text(yaml.safe_dump({args.node_name: {'ros__parameters': params}}, sort_keys=False))
        temporary.chmod(0o600)
        temporary.replace(path)
        print(f'Read {len(names)} move_group parameters into {path}; no execution requested')
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
