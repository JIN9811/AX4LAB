"""Shared face-aligned specimen contacts; no motion or camera operations."""
from itertools import product
from math import cos, radians, sin

import numpy as np

from grasp_mtc_bridge import _pose


# Keep the successful table pitch order. TCP +X is the insertion direction,
# +Y is jaw travel, and TCP X=0 is the leading fingertip plane. The hard-jaw
# contact surface extends behind that plane, so ``bite`` is minus the object
# center's TCP X coordinate, not penetration measured from a specimen edge.
# Compared with the recorded contacts, moving the TCP down 8 mm and reducing
# this offset by 4 mm brings the actual pad overlap toward the face center.
# Heights are for the recorded 50 mm specimen; other heights retain the same
# contact offset relative to the measured specimen center.
PICK_POSES = ((30, .024, .020), (42, .024, .024), (36, .024, .021),
              (50, .024, .024), (56, .023, .027))
FACE_ORDER = (1, 0, 3, 2)


def specimen_face_targets(box, dims, source, opened, *, face_order=FACE_ORDER,
                          min_half_width=0., max_half_width=None, gap=.073, pick_poses=PICK_POSES):
    """Yield centered face contacts in the recorded face/pitch order."""
    box, dims = np.asarray(box, dtype=float), np.asarray(dims, dtype=float)
    if (box.shape != (4, 4) or dims.shape != (3,) or not np.isfinite(box).all()
            or not np.isfinite(dims).all() or np.any(dims <= 0)
            or not np.allclose(box[:3, :3].T @ box[:3, :3], np.eye(3), atol=1e-6)
            or not np.allclose(box[:3, 2], [0., 0., 1.], atol=1e-6)):
        raise ValueError('Face grasps require a finite upright measured specimen box')
    normal = box[:3, 2]
    upper_width = opened - .001 if max_half_width is None else min(max_half_width, opened - .001)
    for side_index, (pitch, bite, height) in product(face_order, pick_poses):
        forward = box[:3, side_index % 2] * (1 if side_index < 2 else -1)
        jaw = np.cross(normal, forward)
        angle = radians(pitch)
        axis = cos(angle) * forward - sin(angle) * normal
        target = np.eye(4)
        target[:3, :3] = np.column_stack((axis, jaw, np.cross(axis, jaw)))
        contact_z = source.z + dims[2] / 2 + height - .025
        target[:3, 3] = box[:3, 3]
        target[:2, 3] += forward[:2] * (bite - sin(angle) * (box[2, 3] - contact_z)) / cos(angle)
        target[2, 3] = contact_z
        pregrasp = target.copy()
        pregrasp[:3, 3] -= gap * axis
        if not source.approach_clear(target, pregrasp):
            continue
        relative = np.linalg.inv(target) @ box
        half_width = .5 * float(np.abs(relative[1, :3]) @ dims)
        if not min_half_width < half_width < upper_width:
            continue
        yield dict(target=target, pregrasp=pregrasp, relative=relative,
                   pitch_deg=pitch, bite_m=bite, half_width=half_width, face=side_index)


def grasp_alignment_cost(target, box):
    """Soft preference: horizontal jaws, then alignment with the specimen faces."""
    jaw = box[:3, :3].T @ target[:3, 1]
    level = np.arcsin(np.clip(abs(jaw[2]), 0., 1.))
    face = np.arccos(np.clip(np.max(abs(jaw[:2])), 0., 1.))
    return float(level + .25 * face)


def relaxed_level_contacts(box, dims, source, candidates, order, *, bite=.024):
    """Keep GraspNet's approach pitch/yaw and the table's centered, level jaws."""
    seen = set()
    for index in sorted(order, key=lambda i: grasp_alignment_cost(candidates[i][1], box)):
        original = candidates[index][1]
        forward = original[:3, 0].copy()
        horizontal = np.linalg.norm(forward[:2])
        if horizontal < .25 or not -.98 < forward[2] <= 0.:
            continue
        heading = forward.copy(); heading[2] = 0.; heading /= horizontal
        key = (round(np.arctan2(heading[1], heading[0]) / radians(5)),
               round(np.arctan2(-forward[2], horizontal) / radians(5)))
        if key in seen:
            continue
        seen.add(key)
        jaw = np.cross([0., 0., 1.], heading)
        target = np.eye(4)
        target[:3, :3] = np.column_stack((forward, jaw, np.cross(forward, jaw)))
        target[:3, 3] = box[:3, 3]
        target[:2, 3] += heading[:2] * bite / horizontal
        if source.contains(target[:3, 3]):
            yield index, target


def _successful_reachability(solve):
    """Reuse exact successful contacts only within this observation's IK screen."""
    successful = set()
    def reachable(target):
        key = np.asarray(target, dtype=np.float64).tobytes()
        if key in successful:
            return True
        if not solve(target):
            return False  # An IK timeout is not proof of unreachability.
        successful.add(key)
        return True
    return reachable


def specimen_face_choices(box, dims, source, opened, *, candidates, order=None,
                          reachable=None, limit=None, side='right', fixed_placement=False):
    """Map GraspNet's ordered approach faces to the shared table contacts.

    GraspNet continues to locate/rank the detected object without an STL. Raw
    roll and edge-biased tip positions are replaced by measured-box contacts.
    Return the existing printer ``choices, targets`` shape, where each target
    retains its raw candidate index for visualization and result attribution.
    """
    from graspnet_mtc_pick import grasp_choices, merge_grasp_choices
    if reachable is not None:
        reachable = _successful_reachability(reachable)
    order = tuple(range(len(candidates)) if order is None else order)
    def compatible(target):
        if not fixed_placement:
            return True
        from scale_transfer_geometry import fixed_attitude_matches
        return fixed_attitude_matches(np.linalg.inv(target) @ box, side)
    forwards = [box[:3, face % 2] * (1 if face < 2 else -1) for face in FACE_ORDER]
    representatives, faces = {}, []
    valid = []
    for candidate in order:
        grasp, target, _, _ = candidates[candidate]
        if not 0 < grasp[1] <= .08:
            continue
        valid.append(candidate)
        face = FACE_ORDER[int(np.argmax([target[:3, 0] @ forward for forward in forwards]))]
        if face not in representatives:
            representatives[face] = candidate
            faces.append(face)
    if not valid or (limit is not None and limit <= 0):
        return [], {}
    # Keep observed directional preference, then permit the other box faces
    # when exact IK or the registered printer opening excludes that direction.
    for face, forward in zip(FACE_ORDER, forwards, strict=True):
        if face not in representatives:
            representatives[face] = max(valid, key=lambda i: candidates[i][1][:3, 0] @ forward)
            faces.append(face)
    orientations = []
    half_turn = np.diag([1., -1., -1., 1.])
    # Prefer flat, centered face contacts on either arm. Retain the proven
    # angled contacts as alternatives when the complete route needs rotation.
    pick_poses = ((0, .024, .025), (10, .024, .025), (15, .024, .025), *PICK_POSES)
    for contact in specimen_face_targets(box, dims, source, opened, face_order=faces,
                                         max_half_width=opened - .002, gap=.04, pick_poses=pick_poses):
        if not source.contains(contact['target'][:3, 3]):
            continue
        for flipped, rotation in enumerate((np.eye(4), half_turn)):
            target = contact['target'] @ rotation
            if compatible(target) and (reachable is None or reachable(target)):
                orientations.append((representatives[contact['face']], target, bool(flipped)))
    # A printer opening can exclude exact box-face headings. Relax heading
    # without rolling the jaws or imposing a fixed approach pitch.
    for candidate, contact in relaxed_level_contacts(box, dims, source, candidates, valid):
        for flipped, rotation in enumerate((np.eye(4), half_turn)):
            target = contact @ rotation
            width = .5 * float(np.abs(target[:3, 1] @ box[:3, :3]) @ dims)
            if width < opened-.002 and compatible(target) and (reachable is None or reachable(target)):
                orientations.append((candidate, target, bool(flipped)))
    choices, targets = [], {}
    # Give distinct poses their first approach before shorter variants consume
    # the budget. Exact IK is evaluated once per orientation, not per distance.
    for gap in (.08, .06, .04):
        for candidate, target, flipped in orientations:
            pregrasp = target.copy()
            pregrasp[:3, 3] -= gap * target[:3, 0]
            if not source.approach_clear(target, pregrasp):
                continue
            index = len(choices)
            choices.append(dict(index=index, pregrasp=_pose(pregrasp), grasp=_pose(target)))
            targets[index] = (candidate, target, flipped, gap)
            if len(choices) == limit:
                break
        if len(choices) == limit:
            break
    # Exact face alignment is a preference, not an eligibility condition.
    # Retain original GraspNet orientations for constrained locations and for
    # cases where a reachable preferred pose has no complete transfer path.
    def fits_and_reaches(target):
        half_width = .5 * float(np.abs(target[:3, 1] @ box[:3, :3]) @ dims)
        return (0 < half_width < opened-.002 and source.contains(target[:3, 3]) and compatible(target)
                and (reachable is None or reachable(target)))
    # Keep the original GraspNet contact and pitch available, but do not let
    # its confidence score outrank a flatter feasible grasp. No fixed 45° gate.
    relaxed_order = sorted(order, key=lambda i: grasp_alignment_cost(candidates[i][1], box))
    alternatives = grasp_choices(candidates, source=source, order=relaxed_order, reachable=fits_and_reaches)
    return merge_grasp_choices((choices, targets), alternatives, limit)
