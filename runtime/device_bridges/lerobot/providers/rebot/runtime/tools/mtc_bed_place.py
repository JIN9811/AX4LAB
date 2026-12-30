"""Registered bed targets for a specimen already grasped on the platen."""
import math
from bed_sampling import disk_offset
from printer_clearance import entry_pose, guide_clearances

import numpy as np

from rebot_vr_mock.point_place import placement_targets

# Repeatable optical placement error in the local X axis of the left bed.
# Correct only the release command, never the registered bed or pick frame.
_BED_TRIM_MM = {'printer_left': -10.}


def exterior_return(spec):
    """Upgrade saved seven-stage resets without changing the authored document."""
    from copy import deepcopy
    result = deepcopy(spec)
    ids = {s['id'] for b in result['branches'] for s in (b, *b['stages'])}
    for branch in result['branches']:
        stages = branch['stages']
        if [s.get('target', s.get('action')) for s in stages] != [
                'carry', 'hover', 'place', 'open', 'detach', 'retreat', 'home']:
            continue
        key = 'bed-exit'
        while key in ids:
            key += '-1'
        ids.add(key)
        stages.insert(-1, dict(id=key, name='Exit straight through the door',
                               target='exit', solver='cartesian'))
    return result


def bed_candidates(relative, reference, dimensions, bed, closed, radius_mm, *, seed, sample_index=0):
    """Sample once per execution, then solve several headings at that same point."""
    upright = int(np.argmax(np.abs(reference[2, :3])))
    plane = np.delete(dimensions, upright)
    inset = .5 * float(np.linalg.norm(plane)) + .003
    radius = min(radius_mm / 1000., max(0., .5 * min(bed.dimensions) - inset))
    # Sample the same independent Sobol stream, with a narrower cross-bed
    # sweep. The wall-side wrist and gripper housing need room on withdrawal.
    lateral_mm = min(10., radius * 1000.)
    dx, dy = disk_offset(bed.surface, sample_index, radius * 1000)
    local_mm = (dx * lateral_mm / (radius * 1000.) if radius else 0., dy)
    trim = _BED_TRIM_MM.get(bed.surface, 0.)
    command = (local_mm[0] + trim, local_mm[1])
    offset = np.asarray(command) / 1000.
    sample = dict(method='scrambled_sobol', index=sample_index, offset_mm=local_mm,
                  lateral_trim_mm=trim, commanded_offset_mm=command,
                  radius_mm=radius*1000., lateral_radius_mm=lateral_mm, run_id=seed)
    point = np.array([bed.x, bed.y, bed.z], dtype=float)
    point[:2] += bed.rotation() @ offset
    # Align a horizontal face to the bed and retain the supported face.
    axis = 1 if upright == 0 else 0
    yaw = bed.yaw - math.atan2(reference[1, axis], reference[0, axis])
    choices, placements = [], {}
    for height in (.033, .055, .018):
        for turn in (0, 1, -1, 2):
            plan = placement_targets(relative, reference, dimensions, point, yaw + turn * math.pi/2,
                                     pre_height=height, support=bed)
            i = len(choices)
            # End the free-space HOME carry outside the posts. The two
            # existing Cartesian stages cross the throat, then lower vertically.
            plan['entry'] = entry_pose(plan['pre'], bed)
            choices.append(dict(index=i, carry=plan['entry'], hover=plan['pre'], place=plan['final'],
                                retreat=plan['pre'], exit=plan['entry'], object_settled_pose=plan['object_settled'],
                                closed_finger=closed))
            placements[i] = dict(bed=plan, point=point, dimensions=dimensions, relative=relative, sample=sample)
    gaps = guide_clearances([c['place'] for c in choices], bed)
    choices = [c for c, gap in zip(choices, gaps) if gap >= 0.]
    if not choices:
        # This rejects only the current grasp. The connected MTC search
        # can still solve another contact at the same sampled bed point.
        raise RuntimeError('MTC planning failed: No setdown orientation clears the printer guides')
    return choices, {c['index']: placements[c['index']] for c in choices}


def camera_candidate(scene, view, mount):
    """The incoming GeneratePose is relative to the registered printer body."""
    from scipy.spatial.transform import Rotation
    from grasp_mtc_bridge import _pose
    from grasp_place import matrix

    body = next(obj for obj in scene.world.collision_objects if obj.id == view['frame'])
    local = np.eye(4)
    local[:3, :3] = Rotation.from_quat(view['quat']).as_matrix()
    local[:3, 3] = view['xyz']
    return dict(index=0, target=_pose(matrix(body.pose) @ local @ np.linalg.inv(mount)))


def next_view(run_id, *, ready=False):
    import json
    from urllib.request import urlopen
    from urllib.parse import urlencode
    from mtc_continuation import task_api_url

    if run_id:
        query = urlencode(dict(run_id=run_id, ready=int(ready)))
        try:
            with urlopen(task_api_url()+'/api/skills/handoff?'+query, timeout=.15) as res:
                return json.load(res).get('view')
        except (OSError, ValueError):
            return None


def plan_camera_return(node, run_id, released, outside):
    """Plan a direct exit with the settled object while carrying to the bed."""
    import copy
    from graspnet_mtc_pick import plan_segments

    view = next_view(run_id)
    if not view or view['side'] != node.side:
        return None
    future = copy.copy(released)
    future.robot_state = node.pick_end_state(released.robot_state, outside)
    goal = camera_candidate(future, view, node.tcp_camera)
    _, paths = plan_segments(node, 'observe', scene_override=future, candidates=[goal],
                             publish_path=False, return_home=True,
                             joint_velocity_scale=view['velocity'], joint_acceleration_scale=view['acceleration'])
    return view, paths
