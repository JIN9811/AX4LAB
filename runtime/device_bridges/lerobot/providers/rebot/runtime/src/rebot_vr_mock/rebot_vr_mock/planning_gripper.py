"""Explicit planning gripper commands, using the existing motor owner's loop."""
import math
from .gripper_width import open_position
from .gripper_coordinates import finger_to_motor

def planning_gripper_target(opening,planning,enabled,fault,hold,side=None):
    if not planning or not enabled or fault or hold:
        raise ValueError('Gripper requires a healthy enabled planning owner')
    return open_position(side) if opening else 0.


def position_target(value, planning, enabled, fault, hold, side=None):
    planning_gripper_target(False, planning, enabled, fault, hold)
    limit=open_position(side)
    if not math.isfinite(value) or not -1e-12 <= value <= limit+1e-12:
        raise ValueError(f'Gripper motor target outside 0..{math.degrees(limit):g} degrees')
    # Only floating-point endpoint roundoff is snapped; observations stay signed.
    return min(limit,max(0.,value))


def trajectory_position(side, names, positions):
    """Convert coupled model fingers without clipping measured coordinates."""
    expected=[f'{side}_gripper_joint1',f'{side}_gripper_joint2']
    if set(names)!=set(expected) or len(names)!=2 or len(positions)!=2:
        raise ValueError('Expected both fingers of one gripper')
    values=dict(zip(names,positions))
    a=finger_to_motor(side, values[expected[0]])
    b=finger_to_motor(side, values[expected[1]])
    if not all(math.isfinite(v) for v in (a,b)) or abs(a-b)>.02:
        raise ValueError('Fingers share one motor; use open/half_open/closed or coupled positions')
    return a


def trajectory_target(side, names, positions):
    return position_target(trajectory_position(side,names,positions),True,True,False,False,side=side)
