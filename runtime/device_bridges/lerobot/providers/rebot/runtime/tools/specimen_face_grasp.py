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
PRINTER_PREFERRED_BITE_M = .012
PLATEN_GRASP_HEIGHT_FRACTION = .10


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


def printer_entry_contacts(box, dims, source, opened):
    """Retain the shallow bite when a turned specimen points the drive at a post."""
    from printer_clearance import guide_clearances

    inward = np.r_[source.rotation()[:, 1], 0.]
    directions = {k: box[:3, k % 2] * (1 if k < 2 else -1) for k in FACE_ORDER}
    face = max(directions, key=lambda k: directions[k] @ inward)
    normal = box[:3, 2]
    forward = directions[face]
    for pitch in (15, 16):
        angle = radians(pitch)
        for fraction in (0., .25, .5, .75, 1.):
            direction = (1.-fraction)*forward + fraction*inward
            direction /= np.linalg.norm(direction)
            jaw = np.cross(normal, direction)
            axis = cos(angle)*direction - sin(angle)*normal
            contact = np.eye(4)
            contact[:3, :3] = np.column_stack((axis, jaw, np.cross(axis, jaw)))
            contact[:3, 3] = box[:3, 3] + direction * (PRINTER_PREFERRED_BITE_M / cos(angle))
            margin = guide_clearances([contact], source)[0]
            if fraction == 0. and margin >= 0.:
                break  # The original face contact is already in the queue.
            if margin < 0. or .5 * (np.abs(jaw @ box[:3, :3]) @ dims) >= opened - .002:
                continue
            pre = contact.copy()
            pre[:3, 3] -= .04 * axis
            if source.contains(contact[:3, 3]) and source.approach_clear(contact, pre):
                yield face, contact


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
    batch = getattr(solve, '__dict__', {}).get('batch')
    if batch is not None:
        def screen(targets):
            # Flush before a duplicate. A success skips that exact pose, a
            # failed query still receives the same retry as in serial mode.
            result = [False] * len(targets)
            pending = {}
            def flush():
                if not pending:
                    return
                answers = batch([targets[i] for i in pending.values()])
                for key, ok in zip(pending, answers, strict=True):
                    result[pending[key]] = ok
                    if ok:
                        successful.add(key)
                pending.clear()
            for i, target in enumerate(targets):
                key = np.asarray(target, dtype=np.float64).tobytes()
                if key in pending or len(pending) == 8:
                    flush()
                if key in successful:
                    result[i] = True
                else:
                    pending[key] = i
            flush()
            return result
        reachable.batch = screen
    return reachable


def _level_platen_faces(points, contacts, box, dims, candidates, order, source, opened, entries):
    """Reframe the same measured body for a level grasp, not for collision planning."""
    points, contacts = np.asarray(points, float), np.asarray(contacts, float)
    for cloud in (points, contacts):
        if cloud.ndim != 2 or cloud.shape[1] != 3 or len(cloud) < 45 or not np.isfinite(cloud).all():
            return
    seen = set()
    for index in order:
        axis = candidates[index][1][:2, 0]
        norm = np.linalg.norm(axis)
        if norm < .25 or axis @ box[:2, 3] <= 0:
            continue
        forward = np.r_[axis / norm, 0.]
        jaw = np.cross([0., 0., 1.], forward)
        basis = np.column_stack((forward, jaw))
        xy = points @ basis
        lo, hi = xy.min(axis=0), xy.max(axis=0)
        span = hi - lo + .002  # same 1 mm per-side padding as fit_specimen_box
        if span[1] / 2 >= opened - .002:
            continue
        key = round(np.arctan2(forward[1], forward[0]) / radians(2))
        if key in seen:
            continue
        seen.add(key)
        frame = box.copy()
        frame[:3, :2] = basis
        depth = contacts @ forward
        center = (lo + hi) / 2
        center[0] = (depth.min() + depth.max()) / 2
        frame[:2, 3] = basis[:2] @ center
        for contact in specimen_face_targets(frame, np.r_[span, dims[2]], source, opened,
                                             face_order=(0,), pick_poses=entries, gap=.04):
            if source.contains(contact['target'][:3, 3]):
                yield index, contact['target'], contact['half_width']


def specimen_face_choices(box, dims, source, opened, *, candidates, order=None,
                          reachable=None, limit=None, side='right', fixed_placement=False,
                          platen_points=None, platen_contacts=None):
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
    if getattr(source, 'surface', None) in ('printer_left', 'printer_right'):
        # The same level face can be reachable in the printer but exceed
        # the loaded arm's reach at the far side of the platen. Sample two
        # shallower TCP offsets as well, keeping the jaw line centered.
        pick_poses = (*pick_poses, (16, PRINTER_PREFERRED_BITE_M, .025), (15, PRINTER_PREFERRED_BITE_M, .025))
    platen = getattr(source, 'surface', None) == 'utm_platen'
    if platen:
        # The measured box is anchored to the lower platen. Its top changes
        # after compression; the original observation and box must not move.
        contact_z = source.z + PLATEN_GRASP_HEIGHT_FRACTION * dims[2]
        headings = dict(zip(FACE_ORDER, forwards, strict=True))
        faces.sort(key=lambda face: float(headings[face][:2] @ box[:2, 3]), reverse=True)
        # Mirror the proven 24-degree left entry in the measured face frame:
        # the face heading reflects with the part, and cross(up, heading)
        # gives a level jaw axis without reflecting the world position.
        entries = ((18, .014, .025), (24, .012, .025), (20, .009, .025))
        if side == 'right':
            entries = (entries[1], entries[0], entries[2])
        pick_poses = (*entries, *pick_poses)

    def contact_pose(pose):
        if not platen:
            return pose
        # Apply only the Z shift, before IK and reconstruction of pregrasp.
        shifted = pose.copy()
        shifted[2, 3] = contact_z
        return shifted

    for contact in specimen_face_targets(box, dims, source, opened, face_order=faces,
                                         max_half_width=opened - .002, gap=.04, pick_poses=pick_poses):
        if not source.contains(contact['target'][:3, 3]):
            continue
        for flipped, rotation in enumerate((np.eye(4), half_turn)):
            target = contact_pose(contact['target']) @ rotation
            if compatible(target):
                orientations.append((representatives[contact['face']], target, bool(flipped), None))
    if getattr(source, 'surface', None) in ('printer_left', 'printer_right'):
        for face, target in printer_entry_contacts(box, dims, source, opened):
            for flipped, rotation in enumerate((np.eye(4), half_turn)):
                tcp = target @ rotation
                if compatible(tcp):
                    orientations.append((representatives[face], tcp, bool(flipped), None))
    # A printer opening can exclude exact box-face headings. Relax heading
    # without rolling the jaws or imposing a fixed approach pitch.
    for candidate, contact in relaxed_level_contacts(box, dims, source, candidates, valid):
        for flipped, rotation in enumerate((np.eye(4), half_turn)):
            target = contact_pose(contact) @ rotation
            width = .5 * float(np.abs(target[:3, 1] @ box[:3, :3]) @ dims)
            if width < opened-.002 and compatible(target):
                orientations.append((candidate, target, bool(flipped), None))
    if reachable is not None:
        batch = getattr(reachable, 'batch', None)
        poses = [entry[1] for entry in orientations]
        results = batch(poses) if batch else map(reachable, poses)
        orientations = [item for item, ok in zip(orientations, results, strict=True) if ok]
    if platen and not orientations and platen_points is not None and platen_contacts is not None:
        for candidate, pose, half in _level_platen_faces(
                platen_points, platen_contacts, box, dims, candidates, valid, source, opened, entries):
            for flipped, rotation in enumerate((np.eye(4), half_turn)):
                target = contact_pose(pose) @ rotation
                if compatible(target) and (reachable is None or reachable(target)):
                    orientations.append((candidate, target, bool(flipped), half))
    choices, targets = [], {}
    # Give distinct poses their first approach before shorter variants consume
    # the budget. Exact IK is evaluated once per orientation, not per distance.
    for gap in (.08, .06, .04):
        for candidate, target, flipped, half in orientations:
            pregrasp = target.copy()
            pregrasp[:3, 3] -= gap * target[:3, 0]
            if not source.approach_clear(target, pregrasp):
                continue
            index = len(choices)
            choices.append(dict(index=index, pregrasp=_pose(pregrasp), grasp=_pose(target)))
            if half is not None:
                choices[-1]['closed_finger'] = half
            targets[index] = (candidate, target, flipped, gap)
            if len(choices) == limit:
                break
        if len(choices) == limit:
            break
    # Exact face alignment is a preference, not an eligibility condition.
    # Retain original GraspNet orientations for constrained locations and for
    # cases where a reachable preferred pose has no complete transfer path.
    def fits(target):
        if platen and side == 'right' and abs(target[2, 1]) > 1e-9:
            return False  # Raw GraspNet roll must not undo the level contact.
        half_width = .5 * float(np.abs(target[:3, 1] @ box[:3, :3]) @ dims)
        return (0 < half_width < opened-.002 and (platen or source.contains(target[:3, 3])) and compatible(target))
    def fits_and_reaches(target):
        return fits(target) and (reachable is None or reachable(target))
    if getattr(reachable, 'batch', None) is not None:
        def screen(poses):
            eligible = [fits(pose) for pose in poses]
            solved = iter(reachable.batch([p for p, ok in zip(poses, eligible) if ok]))
            return [ok and next(solved) for ok in eligible]
        fits_and_reaches.batch = screen
    # Keep the original GraspNet contact and pitch available, but do not let
    # its confidence score outrank a flatter feasible grasp. No fixed 45° gate.
    relaxed_order = sorted(order, key=lambda i: grasp_alignment_cost(candidates[i][1], box))
    if platen:
        # Region.contains rejects depth samples within 6 mm of the floor.
        # Filter the observed pose, not the derived TCP on a compressed part.
        relaxed_order = [i for i in relaxed_order if source.contains(candidates[i][1][:3, 3])]
        candidates = [(g, contact_pose(t), pre, ref) for g, t, pre, ref in candidates]
    alternatives = grasp_choices(candidates, source=source, order=relaxed_order, reachable=fits_and_reaches)
    return merge_grasp_choices((choices, targets), alternatives, limit)
