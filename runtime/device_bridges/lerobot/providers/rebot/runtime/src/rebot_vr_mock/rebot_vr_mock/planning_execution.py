"""Physical MoveIt execution contracts, separate from virtual JTC success."""
import math

DEFAULT_GOAL_TOLERANCE_RAD = math.radians(5.)

def validate_start(names, first, held, tolerance=1e-4):
    if not names or len(names)!=len(first) or len(set(names))!=len(names):
        raise ValueError('Incomplete trajectory start')
    for name,value in zip(names,first):
        previous=held.get(name,float('nan'))
        if not math.isfinite(value) or not math.isfinite(previous) or abs(value-previous)>tolerance:
            raise ValueError(f'{name}: plan start does not match live retained command; replan')

def reached(names, goal, applied, measured, tolerance):
    if len(names)!=len(goal) or not names:return False
    for name,target in zip(names,goal):
        command=applied.get(name,float('nan'));actual=measured.get(name,float('nan'))
        if not all(math.isfinite(v) for v in (target,command,actual)):return False
        if abs(command-target)>1e-4 or abs(actual-target)>tolerance:return False
    return True

def physical_execution_config(config):
    """Use ONLY with PhysicalExecution, which validates the live command start.

    MoveIt's measured-position start test assumes rigid position control. MIT's
    load-bearing position error is not a command discontinuity. The physical
    action proxy replaces that test with a fresh, exact retained-command check.
    """
    from copy import deepcopy
    result=deepcopy(config);old=result['moveit_simple_controller_manager']
    mapped={'controller_names':[]}
    for side in ('left','right'):
        name=f'physical_{side}_arm_controller'
        mapped[name]=old[f'{side}_arm_controller']
        mapped['controller_names'].append(name)
        grip=f'physical_{side}_gripper_controller'
        mapped[grip]=old[f'{side}_gripper_controller']
        mapped['controller_names'].append(grip)
    result['moveit_simple_controller_manager']=mapped
    result['planning_physical_execution']=True
    result['trajectory_execution']['allowed_start_tolerance']=0.
    result['trajectory_execution']['allowed_goal_duration_margin']=3.
    return result
