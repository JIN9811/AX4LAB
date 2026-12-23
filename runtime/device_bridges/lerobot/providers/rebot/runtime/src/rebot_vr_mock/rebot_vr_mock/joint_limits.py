"""RS arm command limits shared by the model and physical output guard.

VR/MoveIt command bounds. The installed Star Arm follower profile is configured
independently. Use tools/joint_diagnostics.py to compare the two.
LeRobot public degrees have direction -1 for every RS joint; this ROS model
uses native motor radians. These are software command limits, not measured
mechanical stops. Gripper calibration and measured positions are independent.
"""
from math import radians

RS_PUBLIC_LIMITS_DEG = (
    (-145., 145.), (-200., 0.), (-200., 0.),
    (-90., 80.), (-90., 90.), (-90., 90.),
)
ARM_POSITION_BOUNDS = tuple(
    tuple(sorted(radians(-value) for value in limits))
    for limits in RS_PUBLIC_LIMITS_DEG
)
