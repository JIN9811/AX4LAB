"""Reorient a measured box on the table, using only the original printer observation."""
from math import atan2, cos, radians, sin

import numpy as np

from rebot_vr_mock.point_place import placement_targets
from utm_placement import utm_placement_point


TABLE_ARM_TARGETS = ('table_carry', 'table_place', 'table_retreat',
                     'table_pregrasp', 'table_grasp', 'table_lift')
TABLE_OBJECT_POSES = ('table_settled_pose', 'table_regrasp_pose')
# World Z at the table release only, shared by the nominal and measured routes.
TABLE_PLACE_TCP_Z_CORRECTION_M = -.002


def settled_on_pan(placement, release_tcp):
    """Preserve the measured release XY and heading as the box settles flat."""
    scale = placement['scale']
    settled = scale['object_settled'].copy()
    if release_tcp is None:
        return settled
    at_release = release_tcp @ placement['relative']
    settled[:2, 3] = at_release[:2, 3]
    rotation = at_release[:3, :3] @ settled[:3, :3].T
    yaw = atan2(rotation[1, 0] - rotation[0, 1], rotation[0, 0] + rotation[1, 1])
    settled[:2, :3] = np.array([[cos(yaw), -sin(yaw)], [sin(yaw), cos(yaw)]]) @ settled[:2, :3]
    return settled


def measured_table_setdown(placement, closed_tcp):
    """Retain the planned specimen pose, including its single release clearance."""
    relative = np.linalg.solve(closed_tcp, placement['scale']['object_settled'])
    target = placement['table']['object_final']
    final = target @ np.linalg.inv(relative)
    # Start from the uncorrected measured grip. Apply the same release trim
    # as the preplanned fallback, even if the closing pose was slightly tilted.
    correction = placement.get('table_tcp_z_correction_m', 0.)
    if correction:
        final[2, 3] += correction
        relative = np.linalg.solve(final, target)
    return relative, final


def print_face(reference, axis, printer_yaw_rad, print_yaw_deg):
    """Resolve a fitted box's quarter-turn ambiguity with the print job axes."""
    angle = printer_yaw_rad + radians(print_yaw_deg) + (np.pi / 2 if axis == 'y' else 0.)
    # Assign X first, then its orthogonal complement. At exactly 45 degrees
    # independent argmax operations could otherwise select the same box face.
    x_angle = printer_yaw_rad + radians(print_yaw_deg)
    projected = reference[:2, :2].T @ [cos(x_angle), sin(x_angle)]
    x = int(np.argmax(np.abs(projected)))
    i = x if axis == 'x' else 1 - x
    sign = 1 if reference[:2, i] @ [cos(angle), sin(angle)] >= 0 else -1
    return 2 * i + (1 if sign > 0 else 2)


def _contacts(face, dims):
    """Keep the jaws across the non-loading axis throughout the turn."""
    up = np.array([0., 0., 1.])
    load = np.eye(3)[(face - 1) // 2] * (1 if face % 2 else -1)
    # TCP +X is the leading fingertip plane. Reserve 12 mm below the tips.
    bite = min(.024, max(0., dims[2] * .5 - .012))
    jaw = np.cross(up, load)
    for tilt in (15, 20):
        forward = -cos(radians(tilt)) * up - sin(radians(tilt)) * load
        local = np.eye(4)
        local[:3, :3] = np.column_stack((forward, jaw, np.cross(forward, jaw)))
        local[:3, 3] = forward * bite
        yield local


def _platen_options(face, local, dims, reference, point, destination, heights):
    # Reuse the table's level-face placement and the arm's calibrated UTM point.
    # Rotation happens on the loaded transfer, never at the open-jaw boundary.
    relative = np.linalg.inv(local)
    # A tall reoriented box can clip the crosshead on the curved HOME
    # transit even with a valid carry endpoint. Keep the original levels,
    # and try the shallower approach first for a tall measured load.
    if .033 in heights and .055 in heights:
        heights = ((.027, *heights) if dims[(face - 1) // 2] >= .060
                   else (*heights, .027))
    options = []
    for yaw in (0, 90, 180, 270):
        for height in heights:
            try:
                target = placement_targets(relative, reference, dims, point, radians(yaw),
                                           up_face=face, pre_height=height, support=destination)
            except ValueError:
                continue
            top = target['object_final'][2, 3] + dims[target['face_axis']] / 2 + height
            if destination.ceiling is None or top < destination.z + destination.ceiling:
                options.append(target)
    return sorted(options, key=lambda item: round(item['final'][0, 0], 6))


def _setdowns(scale_relative, reference, dims, table_point, side, printed_face, tcp_z_correction_m):
    # The measured approach may be oblique. Set the TCP heading first, then
    # solve for the corresponding object yaw without changing the initial grasp.
    incoming = atan2(scale_relative[0, 1], scale_relative[0, 0])
    axis = (printed_face - 1) // 2
    transverse = abs(scale_relative[1, axis]) > abs(scale_relative[0, axis])
    # B601 world-frame approach headings from the two saved workcell scenes.
    headings = (90, 95, 85, 80, 100, 5, 10, 0) if transverse else (5, 10, 0, 15, 90, 85, 95)
    for degrees in headings:
        yaw = radians(degrees if side == 'right' else -degrees) - incoming
        try:
            # Keep carry and open-jaw retreat at their original absolute height.
            pose = placement_targets(scale_relative, reference, dims, table_point, yaw,
                                     up_face=5, pre_height=.055 - tcp_z_correction_m)
        except ValueError:
            continue
        # Compression specifies an axis. Of its two opposing faces, turn
        # the one facing away from the base upward to keep the wrist in reach.
        face = 2 * axis + (1 if pose['object_settled'][0, axis] >= 0 else 2)
        yield pose, face


def table_transfer_candidates(relative, reference, dims, scale_placements, destination, side,
                              closed_finger, open_finger, config, printer_yaw_rad, heights, limit,
                              tcp_z_correction_m):
    from scale_transfer_geometry import NoSupportedPlacement

    printed_face = print_face(reference, config['axis'], printer_yaw_rad, config['print_yaw_deg'])
    half_width = float(dims[1 - (printed_face - 1) // 2] / 2)
    if not 0 < half_width < open_finger - .001:
        raise NoSupportedPlacement('MTC planning failed: table regrasp exceeds the gripper opening')
    table_point = np.array([*config['point_xy_m'], 0.])
    point = utm_placement_point(destination, side, table_regrasp_axis=config['axis'])
    # The second contact is specified in specimen coordinates, so the same
    # UTM solutions work for every scale heading and table orientation.
    contacts = {}
    choices, details = [], {}
    for pan in scale_placements:
        # As on the direct UTM route, calibrate the held frame once after
        # closing. The scale and table support planes stay fixed. The next
        # grasp on the table replaces this transform before the UTM leg.
        held = pan['object_settled'].copy()
        held[2, 3] -= tcp_z_correction_m
        scale_relative = np.linalg.inv(pan['regrasp']) @ held
        for table, face in _setdowns(scale_relative, reference, dims, table_point, side, printed_face,
                                     tcp_z_correction_m):
            if face not in contacts:
                contacts[face] = [(local, _platen_options(face, local, dims, reference, point, destination, heights))
                                  for local in _contacts(face, dims)]
            for local, options in contacts[face]:
                grasp = table['object_settled'] @ local
                approach = grasp.copy()
                approach[:3, 3] -= .055 * grasp[:3, 0]
                lift = grasp.copy()
                lift[2, 3] += .055
                table_relative = np.linalg.inv(local)
                regrasp_pose = grasp @ table_relative
                for utm in options:
                    index = len(choices)
                    choices.append(dict(
                        index=index, closed_finger=float(closed_finger), table_closed_finger=half_width,
                        scale_front=pan['pre'], base_transit=pan['lift'], scale_carry=pan['pre'],
                        scale_hover=pan['hover'], scale_place=pan['final'], scale_retreat=pan['retreat'],
                        scale_regrasp=pan['regrasp'], scale_lift=pan['lift'],
                        scale_settled_pose=pan['object_settled'], scale_regrasp_pose=held,
                        table_carry=table['pre'], table_place=table['final'], table_retreat=table['pre'],
                        table_pregrasp=approach, table_grasp=grasp, table_lift=lift,
                        table_settled_pose=table['object_settled'], table_regrasp_pose=regrasp_pose,
                        carry=utm['pre'], hover=utm['hover'], place=utm['final'], retreat=utm['pre'],
                        object_settled_pose=utm['object_settled']))
                    details[index] = dict(
                        scale=pan, table=table, utm=utm, relative=relative, regrasp_relative=scale_relative,
                        table_relative=table_relative, dimensions=dims, table_point=table_point,
                        table_tcp_z_correction_m=tcp_z_correction_m,
                        print_axis=config['axis'], face=face, printed_face=printed_face, printer_yaw_rad=printer_yaw_rad,
                        utm_tcp_z_correction_m=0., scale_point=np.array(pan['point']), point=point)
                    if limit is not None and len(choices) >= limit:
                        return choices, details
    if not choices:
        raise NoSupportedPlacement('MTC planning failed: no supported scale/table/UTM placement for this grasp')
    return choices, details
