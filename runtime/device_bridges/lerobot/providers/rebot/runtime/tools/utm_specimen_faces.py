"""Geometry and IK seeds from the right-arm UTM transfer verified on 2026-11-30."""

from itertools import product
from math import radians

import numpy as np

from grasp_mtc_bridge import _pose
from rebot_vr_mock.gripper_coordinates import model_finger_position
from rebot_vr_mock.point_place import placement_targets
from specimen_face_grasp import PICK_POSES, specimen_face_targets
from utm_placement import utm_placement_point


# Radians, right_joint1 through right_joint6. These are seed configurations
# from the successful planner's source approach and previous carry records.
PREGRASP_IK_SEED = (-.517969173, 2.288639210, .833476585, -.565688430, -.383779253, -1.216123374)
CARRY_IK_SEED = (-.785460344, 3.125888673, 1.565272493, 1.166672354, 1.007894209, -.584053966)

# Collision envelope used in the verified transfer of the 50 mm specimen.
SPECIMEN_DIMENSIONS = (.051, .051, .050)

PLACE_YAWS = (180, 175, 185, 90, 270, 0, 165, 195)
PLACE_HEIGHTS = (.033, .055, .022)
TABLE_PLACE_YAWS = {'right': 90, 'left': 270}


def overhead_table_candidates(box, dims, source, destination, opened, side):
    """Reuse the table turn when a side entry cannot reach the platen.

    Grasp along the vertical centerline, then present a level side face.
    Keep the direct table target, attachment and native transfer stages.
    """
    from table_regrasp import _contacts, _platen_options
    point = utm_placement_point(destination, side)
    choices, results = [], {}
    # Try the loading direction facing away from the bases first, independent
    # of the fitted box's arbitrary 90 degree choice of horizontal basis.
    faces = sorted(range(1, 5), key=lambda f: -box[0, (f-1)//2] * (1 if f % 2 else -1))
    for face in faces:
        width = dims[1 - (face-1)//2] * .5
        if not 0 < width < opened - .001:
            continue
        for local in _contacts(face, dims):
            target = box @ local
            pre = target.copy()
            pre[:3, 3] -= .055 * target[:3, 0]
            if not source.approach_clear(target, pre):
                continue
            lift = target.copy()
            lift[2, 3] += .055
            for place in _platen_options(face, local, dims, box, point, destination, (.033, .055)):
                if place['final'][0, 0] > -.9:
                    continue
                i = len(choices)
                choices.append(dict(index=i, pregrasp=_pose(pre), grasp=_pose(target), lift=_pose(lift),
                                    carry=_pose(place['pre']), hover=_pose(place['hover']),
                                    place=_pose(place['final']), retreat=_pose(place['pre']),
                                    closed_finger=model_finger_position(side, width)))
                results[i] = dict(place, candidate=i, relative=np.linalg.inv(local),
                                  target=target, point=point, dimensions=dims)
    return choices, results


def recorded_specimen_geometry(observed_box, observed_dimensions, support_z):
    """Locate the measured 50 mm specimen with the recorded collision envelope."""
    dimensions = np.array(SPECIMEN_DIMENSIONS)
    observed = np.asarray(observed_dimensions)
    if not np.isfinite(observed).all() or np.any(abs(observed - dimensions) > .012):
        raise ValueError('Observed dimensions differ from the recorded 50 mm UTM specimen')
    box = observed_box.copy()
    box[2, 3] = support_z + dimensions[2] / 2
    return box, dimensions


def specimen_face_candidates(box, dims, source, destination, opened, *, side='right', limit):
    """Construct the recorded face-relative targets at the currently observed specimen."""
    grasps = []
    for contact in specimen_face_targets(box, dims, source, opened,
                                         min_half_width=.020, max_half_width=.030):
        target, pregrasp, relative = (contact[key] for key in ('target', 'pregrasp', 'relative'))
        pitch, bite, half_width = (contact[key] for key in ('pitch_deg', 'bite_m', 'half_width'))
        lift = target.copy()
        lift[2, 3] += .052
        goals = dict(pregrasp=_pose(pregrasp), grasp=_pose(target), lift=_pose(lift),
                     closed_finger=model_finger_position(side, half_width))
        if side == 'right':
            goals.update(pregrasp_seed=PREGRASP_IK_SEED, carry_seed=CARRY_IK_SEED)
        grasps.append((goals, target, relative, pitch, bite))

    # Try the successful yaw/height for each distinct grasp in the first round.
    # Use the original alternate headings/heights for the remaining MTC budget.
    proven = (TABLE_PLACE_YAWS[side], .033)
    placements = [proven, *(intent for intent in product(PLACE_YAWS, PLACE_HEIGHTS) if intent != proven)]
    point = utm_placement_point(destination, side)
    pairs = sorted(product(enumerate(grasps), enumerate(placements)),
                   key=lambda pair: (pair[1][0] != 0, pair[0][0] + pair[1][0], pair[1][0]))
    candidates, results = [], {}
    for (grasp_id, (goals, target, relative, pitch, bite)), (_, (yaw, height)) in pairs:
        try:
            place = placement_targets(relative, box, dims, point, radians(yaw), up_face=5,
                                      pre_height=height, support=destination)
        except ValueError:
            continue
        top = place['object_final'][2, 3] + dims[2]/2 + height
        if destination.ceiling is not None and top >= destination.z + destination.ceiling:
            continue
        index = len(candidates)
        candidates.append(dict(goals, index=index, carry=_pose(place['pre']), hover=_pose(place['hover']),
                               place=_pose(place['final']), retreat=_pose(place['pre'])))
        results[index] = dict(place, candidate=grasp_id, relative=relative, point=point,
                              dimensions=dims, target=target, pitch_deg=pitch, bite_m=bite)
        if len(candidates) == limit:
            break
    if not candidates:
        raise RuntimeError('No specimen face fits the recorded grasp and UTM release geometry')
    return candidates, results
