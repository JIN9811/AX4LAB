"""Opt-in official Ruckig postprocessing for the physical OMPL planning session."""
from copy import deepcopy
import math


def smooth_ompl(config, max_jerk=5.0):
    if not math.isfinite(max_jerk) or max_jerk<=0:
        raise ValueError('Joint jerk limit must be finite and positive')
    result=deepcopy(config)
    adapters=result['ompl']['response_adapters']
    smoothing='default_planning_response_adapters/AddRuckigTrajectorySmoothing'
    if smoothing not in adapters:
        index=adapters.index('default_planning_response_adapters/AddTimeOptimalParameterization')
        adapters.insert(index+1,smoothing)
    # Trial setting, not a manufacturer limit. Preserve gripper and all existing
    # position/velocity/acceleration limits and controller configuration.
    for side in ('left','right'):
        for joint in range(1,7):
            result['robot_description_planning']['joint_limits'][f'{side}_joint{joint}'].update(
                has_jerk_limits=True,max_jerk=float(max_jerk))
    return result
