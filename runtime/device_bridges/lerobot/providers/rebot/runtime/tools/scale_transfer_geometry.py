"""Table placement geometry for a held scale/regrasp/UTM continuation."""
from itertools import product
from dataclasses import replace
import math
import numpy as np

from scale_weigh import plan_scale_pan
from rebot_vr_mock.point_place import placement_targets
from utm_placement import utm_placement_point


POSE_TARGETS = ('scale_front', 'base_transit', 'scale_carry', 'scale_hover', 'scale_place', 'scale_retreat',
                'scale_regrasp', 'scale_lift', 'carry', 'hover', 'place', 'retreat')

# User calibration, 2026-12-07: another -5 mm for both arms (total -10 mm).
# Negative lowers the TCP after scale regrasp.
# Apply once in the held-frame model, keeping UTM support and release gap fixed.
UTM_REGRASP_TCP_Z_CORRECTION_M = -.010

# Current registered right-arm route, solved 2026-12-02 at 17:56.
RIGHT_SCALE_CARRY_SEED = (.687453190026, 2.750232728037, 1.753573175097,
                          .702088200582, -.937397742865, .558223517168)
RIGHT_UTM_CARRY_SEED = (-.946211947499, 2.691897198121, 1.172172195569,
                       1.000269399675, .321386558914, -.588636253124)

# Independent left-arm IK solutions from the collision-checked 2026-12-02
# scale/UTM route. They are seeds, not commanded or mirrored right-arm goals.
LEFT_SCALE_CARRY_SEED = (-.640052278763, 2.878428401215, 2.006816257474,
                         .469319674168, 1.084429317394, -.442940597035)
LEFT_UTM_CARRY_SEED = (.808252189860, 2.930896578664, 1.388362321125,
                       1.232876382450, -.926557708829, .552284133656)


class NoSupportedPlacement(RuntimeError):
    """The existing support geometry supplies no scale/UTM placement."""


def scale_transfer_supported(relative, reference, dimensions, scale, destination, side, closed_finger):
    """Cheap, conservative admission before a full connected pickup solve.

    Reuse the real placement generator. A 1 mm allowance on these temporary
    support copies keeps boundary contacts for the actual FK-based solve
    (the exact IK tolerance is 0.1 mm). Never use these copies for planning,
    collision checking or motion; the original supports remain authoritative.
    """
    def relaxed(support):
        return replace(support, size=support.size + .002, depth=support.dimensions[1] + .002,
                       ceiling=None if support.ceiling is None else support.ceiling + .001)
    try:
        scale_transfer_candidates(relative, reference, dimensions, relaxed(scale), relaxed(destination),
                                  side, closed_finger, aligned_placements=True,
                                  approach_heights=(.033,.055), scale_entry_search=True)
    except NoSupportedPlacement:
        return False
    return True


def fixed_transfer_attitudes(side):
    """TCP rotations from the solved current right / retained left routes."""
    pitch = math.radians(10 if side == 'right' else 15)
    cp, sp = math.cos(pitch), math.sin(pitch)
    tilt = np.array([[cp, 0., sp], [0., 1., 0.], [-sp, 0., cp]])
    def heading(degrees):
        yaw = math.radians(degrees)
        c, s = math.cos(yaw), math.sin(yaw)
        return np.array([[c, -s, 0.], [s, c, 0.], [0., 0., 1.]]) @ tilt
    return heading(4.0394272664 if side == 'right' else 0), heading(150 if side == 'right' else 180)


def fixed_attitude_matches(relative, side):
    _, rotation = fixed_transfer_attitudes(side)
    return bool(np.allclose((rotation @ np.asarray(relative)[:3,:3])[:,2], [0.,0.,1.], atol=.002, rtol=0))


def pan_clearance_offset(scale, right_body):
    """Optional near-center TCP for the narrow passage beside the right X2D."""
    if right_body is None:
        return None
    # Local -X faces the pan. Use the registered collision mesh extents.
    rot = right_body[:2, :2]
    local = rot.T @ (np.array([scale.x, scale.y]) - right_body[:2, 3])
    gap = -local[0] - .1978
    if local[1] < -.240 or local[1] > .2305 or gap >= .074:
        return None
    # Clear the opened jaw and shorten reach at the back of the pan.
    # The pan and its circular footprint remain at their measured location.
    return rot @ [-min(.012, .074 - gap), -min(.008, max(0., local[1] + .120))]


def scale_transfer_candidates(relative, reference, dimensions, scale, destination, side,
                              closed_finger, *, placement_yaws=(180,175,185,90,270,0,165,195),
                              placement_heights=(.033,.055,.022), limit=None, preferred_frames=None,
                              fixed_attitudes=False, aligned_placements=False, approach_heights=(.055,),
                              scale_entry_search=False, table_regrasp=None, printer_yaw_rad=None,
                              open_finger=None, table_tcp_z_correction_m=0., scale_clearance_yaw_deg=None,
                              right_printer_body=None):
    """Keep the existing held transform; only choose supported placement headings."""
    if side not in ('left', 'right'):
        raise ValueError('A scale continuation belongs to one explicitly selected arm')
    relative, reference = np.asarray(relative), np.asarray(reference)
    regrasp_relative = relative.copy()
    # Placement uses specimen face +Z upward. Raising its modeled center in
    # the TCP frame lowers the solved TCP by the signed world-Z calibration.
    regrasp_relative[:3,3] -= relative[:3,2] * UTM_REGRASP_TCP_Z_CORRECTION_M
    dims = np.asarray(dimensions)
    heading = math.atan2(reference[1,0], reference[0,0])
    scale_placements = []
    axes = (90 if side == 'right' else 270, 0, 180, 270 if side == 'right' else 90)
    # Keep the specimen level, but allow the same modest heading alternatives
    # as table placement. A cardinal-only rule can make the high scale unreachable.
    scale_intents = [(axis+delta,height) for height in placement_heights
                     for offset in (0,15,30,45) for axis in axes
                     for delta in ((0,) if offset==0 else (offset,-offset))]
    scale_intents = list(dict.fromkeys((*( (math.degrees(heading),h) for h in placement_heights), *scale_intents)))
    if fixed_attitudes:
        if not fixed_attitude_matches(relative, side):
            raise RuntimeError('MTC planning failed: grasp does not match the fixed scale/UTM attitude')
        scale_rotation, _ = fixed_transfer_attitudes(side)
        def object_heading(rotation):
            world = rotation @ relative[:3,:3]
            return math.degrees(math.atan2(world[1,0], world[0,0]))
        scale_intents = [(object_heading(scale_rotation), .033)]
    elif aligned_placements:
        # Keep the observed specimen heading at the scale. TCP pitch/roll and
        # height follow its actual grasp-relative transform, never a preset.
        observed = math.degrees(heading)
        scale_intents = [(observed, .033)]
        if scale_entry_search:
            # Keep the measured grasp. A yaw at the pan may make its entry
            # waypoint unreachable even if the final placement fits. Try the
            # existing higher carry and approach the nearest cardinal in two
            # steps within the first 15 degree interval of the table search.
            delta = max(-15., min(15., math.remainder(observed, 90.)))
            angles = [observed]
            if abs(delta) > 1e-6:
                angles.extend((observed - delta / 2., observed - delta))
            if scale_clearance_yaw_deg is not None:
                # The back of the open finger can touch the right printer.
                # Pivot about the fingertip center, keeping the pan position,
                # actual grasp, and all original orientation alternatives.
                tcp = reference[:3,:3] @ relative[:3,:3].T
                current = math.degrees(math.atan2(tcp[1,0], tcp[0,0]))
                turn = math.remainder(scale_clearance_yaw_deg - current, 360.)
                if -15. <= turn < 0. and all(abs(observed+turn-a) > .1 for a in angles):
                    angles.insert(0, observed + turn)
            scale_intents = [(angle, height) for angle in angles for height in (.033, .055)]
    intents = [(yaw, height, (0., 0.)) for yaw, height in scale_intents]
    offset = pan_clearance_offset(scale, right_printer_body)
    if offset is not None and scale_entry_search and aligned_placements and not fixed_attitudes:
        tcp = reference[:3,:3] @ relative[:3,:3].T
        heading_tcp = math.degrees(math.atan2(tcp[1,0], tcp[0,0]))
        # The open finger sweeps toward the right printer. Rotate around the
        # contact without tilting the specimen. Keep every centered option.
        # Prefer the lateral clearance. If a long grasp offset puts a corner
        # outside the round pan, reduce the reach adjustment before giving up.
        additional = []
        for angle in (-13., -11.):
            yaw = math.degrees(heading) + math.remainder(angle - heading_tcp, 360.)
            for candidate in (offset, (0., offset[1]), (0., offset[1] * 2 / 3)):
                try:
                    plan_scale_pan(relative, reference, dims, scale, yaw=math.radians(yaw)-heading,
                                   pre_height=.033, tcp_offset_xy=candidate)
                except ValueError:
                    continue
                additional.extend((yaw, h, candidate) for h in (.033, .055))
                break
        intents = additional + intents
    for yaw, height, tcp_offset in intents:
        try:
            placement = plan_scale_pan(relative, reference, dims, scale,
                                       yaw=math.radians(yaw)-heading, pre_height=height, tcp_offset_xy=tcp_offset)
            # Weigh with open fingers 10 mm above release, then return to the
            # same release TCP. Never descend by the specimen's settlement.
            placement['regrasp'] = placement['final'].copy()
            placement['retreat'] = placement['final'].copy()
            placement['retreat'][2,3] += .010
            # No inferred scale-settlement compensation. Only apply the
            # explicitly requested regrasp/UTM calibration to the pickup frame.
            placement['regrasp_relative'] = regrasp_relative.copy()
            scale_placements.append(placement)
        except ValueError:
            continue
    if table_regrasp is not None:
        from table_regrasp import table_transfer_candidates
        return table_transfer_candidates(relative, reference, dims, scale_placements, destination, side,
                                         closed_finger, open_finger, table_regrasp, printer_yaw_rad,
                                         approach_heights, limit, table_tcp_z_correction_m)
    proven = (90, .055 if side == 'left' else .033)
    headings = tuple(dict.fromkeys((math.degrees(heading), *placement_yaws, *range(0,360,15))))
    intents = [proven, *(item for item in product(headings, placement_heights) if item != proven)]
    if fixed_attitudes or aligned_placements:
        # Reuse the table route's specimen heading, not a fixed world TCP
        # heading: the latter rotates the placed part with its grasped face.
        from utm_specimen_faces import TABLE_PLACE_YAWS
        yaw = TABLE_PLACE_YAWS[side]
        # Four face-equivalent headings keep every edge parallel to the table.
        # Retain the table preference first; no diagonal placement fallback.
        intents = [((yaw + delta) % 360, h) for h in approach_heights for delta in (0, 90, -90, 180)]
    point = utm_placement_point(destination, side)
    utm_placements = []
    for yaw, height in intents:
        try:
            utm = placement_targets(regrasp_relative, reference, dims, point, math.radians(yaw),
                                    up_face=5, pre_height=height, support=destination)
        except ValueError:
            continue
        if destination.ceiling is not None and utm['object_final'][2,3] + dims[2]/2 + height >= destination.z + destination.ceiling:
            continue
        utm_placements.append(utm)
    if preferred_frames is not None:
        # Reuse the successful table carry orientations as cheap ordering
        # hints. Do not run another IK service loop before the native solve.
        def rank(placement, frame):
            rotation = frame[:3,:3].T @ placement['pre'][:3,:3]
            angle = math.degrees(math.acos(float(np.clip((np.trace(rotation)-1)/2,-1.,1.))))
            yaw = math.degrees(math.atan2(placement['object_settled'][1,0], placement['object_settled'][0,0])) % 90
            return (int(angle/20), min(yaw,90-yaw), angle)
        if not (aligned_placements and scale_entry_search):
            scale_placements.sort(key=lambda item: rank(item, preferred_frames['scale_carry']))
        utm_placements.sort(key=lambda item: rank(item, preferred_frames['carry']))
    combinations = sorted(product(enumerate(scale_placements), enumerate(utm_placements)),
                          key=lambda pair: ((max(pair[0][0],pair[1][0]), pair[0][0]+pair[1][0],pair[1][0])
                              if preferred_frames is not None else
                              (not(pair[1][0]==0 and pair[0][0]<(60 if limit is None else limit)//2),pair[0][0]+pair[1][0],pair[1][0])))
    # Rank only; never discard a valid path for being rotated. Keeping the
    # observed heading at both supports has zero cost. Existing IK preferences
    # break ties, without another IK pass or a fixed-angle constraint.
    def rotation_angle(first, second):
        return math.acos(float(np.clip((np.trace(first.T @ second)-1)/2, -1., 1.)))
    def rotation_cost(pair):
        scale_rotation = pair[0][1]['object_settled'][:3,:3]
        utm_rotation = pair[1][1]['object_settled'][:3,:3]
        return round(rotation_angle(reference[:3,:3], scale_rotation)
                     + rotation_angle(scale_rotation, utm_rotation), 6)
    if not (fixed_attitudes or aligned_placements):
        combinations.sort(key=rotation_cost)
    if aligned_placements and scale_entry_search:
        # Keep all old UTM options first, in their original order. The native
        # solver independently ranks IK and validates each complete trajectory.
        combinations.sort(key=lambda pair: pair[0][0])
    choices, details = [], {}
    for (_, scale_place), (_, utm_template) in combinations:
        index = len(choices)
        # The scale release gap is not an additional UTM placement offset.
        regrasp_relative = scale_place['regrasp_relative']
        utm = dict(utm_template)
        choices.append(dict(index=index, closed_finger=float(closed_finger),
            scale_front=scale_place['pre'].copy(), base_transit=scale_place['lift'].copy(),
            scale_carry=scale_place['pre'], scale_hover=scale_place['hover'],
            scale_place=scale_place['final'], scale_retreat=scale_place['retreat'],
            scale_regrasp=scale_place['regrasp'], scale_lift=scale_place['lift'],
            carry=utm['pre'], hover=utm['hover'], place=utm['final'], retreat=utm['pre'],
            scale_settled_pose=scale_place['object_settled'],
            scale_regrasp_pose=scale_place['regrasp'] @ regrasp_relative,
            object_settled_pose=utm['object_settled']))
        details[index] = dict(scale=scale_place, utm=utm, relative=relative, regrasp_relative=regrasp_relative, dimensions=dims,
                              utm_tcp_z_correction_m=UTM_REGRASP_TCP_Z_CORRECTION_M,
                              scale_point=np.array(scale_place['point']), point=point)
        if limit is not None and len(choices) >= limit:
            break
    if not choices:
        raise NoSupportedPlacement('MTC planning failed: no supported reachable scale/UTM placement for this grasp')
    return choices, details
