"""Existing planning-gripper command units, applied only to the PhysX runtime."""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'src/rebot_vr_mock'))
from rebot_vr_mock.gripper_coordinates import motor_to_finger
from rebot_vr_mock.gripper_width import open_position
from rebot_vr_mock.planning_gripper import position_target, trajectory_target


def validate_trajectory(side, names, points):
    # Physical B601 jaws share one drive; an independent-finger command must
    # not pass in simulation when the existing physical controller rejects it.
    for _, positions, _ in points:
        trajectory_target(side, names, positions)


def command_position(runtime, side, motor_radians):
    if side not in ('left', 'right'):
        raise ValueError('Unknown gripper')
    ready = (runtime.timeline.is_playing() and not runtime.physics_pending
             and time.monotonic()-runtime.last_step < 1.)
    value = position_target(motor_radians, True, ready, runtime.error, False, side)
    if side+'_gripper' in runtime.reserved:
        raise ValueError('Gripper controller busy')
    finger = motor_to_finger(side, value)
    names = [f'{side}_gripper_joint{i}' for i in (1, 2)]
    if any(not runtime.limits[n][0]-1e-7 <= finger <= runtime.limits[n][1]+1e-7 for n in names):
        raise ValueError('Calibrated gripper target exceeds exported rails')
    runtime.target.update(dict.fromkeys(names, finger))


def install(runtime):
    if os.environ.get('ROS_DOMAIN_ID') != '75':
        raise RuntimeError('PhysX gripper adapter requires isolated domain 75')
    from std_srvs.srv import SetBool
    from rcl_interfaces.srv import SetParameters
    from rcl_interfaces.msg import ParameterType, SetParametersResult
    services = []
    for side in ('left', 'right'):
        def opening(request, response, side=side):
            try:
                command_position(runtime, side, open_position(side) if request.data else 0.)
                response.success = True
                response.message = 'PhysX gripper target accepted; arrival/contact requires feedback'
            except ValueError as exc:
                response.success = False
                response.message = str(exc)
            return response

        def position(request, response, side=side):
            try:
                if (len(request.parameters) != 1 or request.parameters[0].name != 'motor_radians'
                        or request.parameters[0].value.type != ParameterType.PARAMETER_DOUBLE):
                    raise ValueError('Expected one motor_radians double')
                command_position(runtime, side, request.parameters[0].value.double_value)
                result = SetParametersResult(successful=True, reason='PhysX target accepted')
            except ValueError as exc:
                result = SetParametersResult(successful=False, reason=str(exc))
            response.results = [result]
            return response

        services.append(runtime.node.create_service(SetBool, '/hardware/planning_gripper/'+side, opening))
        services.append(runtime.node.create_service(SetParameters, '/hardware/planning_gripper_position/'+side, position))
    return services
