"""Opt-in planning configuration for the measured folded home.

Never apply this to the VR path or the general robot description. The relaxed
planner pairs and final original-collision validator are installed together.
"""
from copy import deepcopy
import math
import xml.etree.ElementTree as ET

START_ANGLE_TOLERANCE_RAD = math.radians(0.1)


def measured_home_planning(srdf, config):
    config = deepcopy(config)
    root = ET.fromstring(srdf)
    for side in ('left', 'right'):
        ET.SubElement(root, 'disable_collisions', link1=f'{side}_link2',
                      link2=f'{side}_link5', reason='ValidatedMeasuredHomeOnly')
    pipeline = config['ompl']
    pipeline['planning_plugins'] = ['rebot_pinocchio_kinematics/ClearanceOMPLPlanner']
    config['planning_transit_clearance_m'] = 0.0
    config['planning_clearance_transition_rad'] = .15
    config['planning_clearance_transition_m'] = .05
    pipeline['request_adapters'].insert(2, 'rebot_pinocchio_kinematics/MeasuredStartBounds')
    # Validate before displaying or returning a trajectory. The validator restores
    # these two pair checks, uses the 3 mm home gap, and permits larger HOLD
    # overlap only with fresh collision-free measured evidence and a separating path.
    pipeline['response_adapters'].insert(1, 'rebot_pinocchio_kinematics/HomeContactValidation')
    pipeline['planner_configs'] = {'RRTConnect': {'type': 'geometric::RRTConnect', 'range': 0.0}}
    # Seeed provides one-arm settings only. Explicitly configure the 12-DOF
    # group instead of letting OMPL fall back to a coarser default sampler.
    pipeline['both_arms'] = dict(default_planner_config='RRTConnect',
        planner_configs=['RRTConnect'],longest_valid_segment_fraction=.001)
    # TOTG may change the geometric path. Keep that change small before the
    # existing full-path collision validator; never relax collision rejection.
    pipeline.setdefault('totg', {})['path_tolerance'] = .001
    config['trajectory_execution']['allowed_start_tolerance'] = 0.05
    return ET.tostring(root, encoding='unicode'), config


def recovery_planning_model(urdf, observed, held=None):
    """Session-only search envelope; final validator enforces inward-only recovery.

    The official URDF is not edited. The observed start has a 0.1-degree
    sampling margin near each bound, capped by the existing 0.05-rad recovery limit. This
    avoids rebuilding the whole scene for encoder jitter during initial ON;
    the final validator still enforces the original bounds and inward motion.
    """
    root=ET.fromstring(urdf)
    names=[];lower=[];upper=[]
    for side in ('left','right'):
        for index,q in enumerate(observed[side][:6],1):
            limit=root.find(f"joint[@name='{side}_joint{index}']/limit")
            lo=float(limit.get('lower'));hi=float(limit.get('upper'))
            if held is not None:
                target=held[side][index-1]
                if not math.isfinite(target):raise ValueError('Invalid retained HOLD target')
                if target<lo:q=min(q,target)
                elif target>hi:q=max(q,target)
            if not math.isfinite(q) or q<lo-.05 or q>hi+.05:
                raise ValueError('Measured start exceeds existing recovery tolerance')
            padded_lo=max(lo-.05,min(lo,q-START_ANGLE_TOLERANCE_RAD))
            padded_hi=min(hi+.05,max(hi,q+START_ANGLE_TOLERANCE_RAD))
            if padded_lo<lo or padded_hi>hi:
                names.append(f'{side}_joint{index}');lower.append(lo);upper.append(hi)
                limit.set('lower',str(padded_lo));limit.set('upper',str(padded_hi))
    return ET.tostring(root,encoding='unicode'), dict(
        planning_recovery_joint_names=names,planning_recovery_lower=lower,planning_recovery_upper=upper)
