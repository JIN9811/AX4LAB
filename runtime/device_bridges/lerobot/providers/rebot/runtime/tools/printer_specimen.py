#!/usr/bin/env python3
"""Replay a registered specimen STL on a measured X2D print bed."""
from dataclasses import dataclass
import argparse
import copy
import hashlib
import json
import math
from pathlib import Path
import re
import sys
import time

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src/rebot_vr_mock'))
sys.path.insert(0, str(ROOT / 'console'))

from grasp_search_surfaces import BED_CENTER_Y, BED_SIZE, BED_ZERO_MM, PRINTERS, Surface, offset, read_json
from grasp_surface_selection import support_region
from rebot_tasks.stl_library import StlLibrary, _facets, valid_stl_id
from rebot_vr_mock.foundation_grasp import model_candidates, model_geometry, table_supported_pose
from rebot_vr_mock.grasp_search import Region
from rebot_vr_mock.yolo_grasp import display_grasp


BED_MEASUREMENT_SCHEMA = 'rebot.printer_wrist_bed.v1'
MAX_EVIDENCE_AGE_S = 5.
BED_AGREEMENT_MM = 2.


def _is_number(value):
    try:
        return type(value) in (float, int) and math.isfinite(value)
    except OverflowError:
        return False


def _rotation2(degrees):
    radians = math.radians(degrees % 360.)
    c, s = math.cos(radians), math.sin(radians)
    return np.array([[c, -s], [s, c]])


@dataclass(frozen=True)
class PrinterSpecimenPlacement:
    """Rotated mesh footprint center in bed-relative mm and CCW model yaw."""

    stl_id: str
    x_mm: float = 0.
    y_mm: float = 0.
    yaw_deg: float = 0.
    print_job_id: str | None = None

    def __post_init__(self):
        valid_stl_id(self.stl_id)
        if not all(_is_number(x) for x in (self.x_mm, self.y_mm, self.yaw_deg)):
            raise ValueError('Placement X, Y and yaw must be finite numbers')
        if self.print_job_id is not None and (
                not isinstance(self.print_job_id, str)
                or not re.fullmatch(r'[A-Za-z0-9._:-]{1,128}', self.print_job_id)):
            raise ValueError('Invalid print job ID')


def placement_from_ax4lab(stl_id, print_job_id, object_bounds_mm, *, yaw_deg, plate_to_bed_yaw_deg):
    """Map X2D sliced extrusion bounds and explicit yaw to the centered bed frame.

    The caller provides the sliced model's upright orientation and the plate
    axis alignment with the workcell's bed model.
    """
    if not isinstance(object_bounds_mm, dict) or object_bounds_mm.get('source') != 'extrusion_moves':
        raise ValueError('AX4LAB placement requires object bounds from actual extrusion moves')
    xy = [object_bounds_mm.get(key) for key in ('center_x_mm', 'center_y_mm')]
    size_mm = BED_SIZE * 1000.
    if not all(_is_number(x) and 0. <= x <= size_mm for x in xy):
        raise ValueError('AX4LAB object center is outside the X2D plate')
    if not print_job_id or not all(_is_number(x) for x in (yaw_deg, plate_to_bed_yaw_deg)):
        raise ValueError('AX4LAB placement requires a print job ID, model yaw and plate axis yaw')
    x, y = _rotation2(plate_to_bed_yaw_deg) @ (np.array(xy) - size_mm / 2.)
    return PrinterSpecimenPlacement(stl_id, float(x), float(y),
                                    (yaw_deg % 360. + plate_to_bed_yaw_deg % 360.) % 360., print_job_id)


def _fresh(record, now):
    timestamp = record.get('timestamp')
    return _is_number(timestamp) and 0. <= now - timestamp <= MAX_EVIDENCE_AGE_S


def measured_printer_region(printer, layout, measurement, moveit, *, now=None):
    """Resolve a horizontal support using D405 and a matching MoveIt revision."""
    if printer not in PRINTERS:
        raise ValueError('Select printer_left or printer_right')
    if not all(isinstance(record, dict) for record in (layout, measurement, moveit)):
        raise ValueError('Layout, D405 measurement and MoveIt evidence must be JSON objects')
    now = time.time() if now is None else now
    if not _is_number(now):
        raise ValueError('Invalid evidence time')
    if (measurement.get('schema') != BED_MEASUREMENT_SCHEMA or measurement.get('surface') != printer
            or measurement.get('accepted') is not True
            or not _fresh(measurement, now)):
        raise RuntimeError(f'Fresh D405 bed measurement required for {printer}')
    measured_revision = measurement.get('layout_revision')
    applied_revision = measurement.get('applied_layout_revision', measured_revision)
    revision = layout.get('revision')
    if (not all(type(value) is int for value in (revision, measured_revision, applied_revision))
            or not 0 <= measured_revision <= applied_revision or applied_revision != revision):
        raise RuntimeError('D405 bed measurement and current layout revision differ')
    bed_revision = layout.get('bed_revision',0)
    if measurement.get('applied_bed_revision', measurement.get('bed_revision',0)) != bed_revision:
        raise RuntimeError('D405 measurement and current printer-bed revision differ')
    if (moveit.get('state') != 'connected' or not _fresh(moveit, now)
            or moveit.get('revision') != revision or moveit.get('source_revision') != revision
            or moveit.get('bed_revision',0) != bed_revision or moveit.get('source_bed_revision',0) != bed_revision):
        raise RuntimeError('MoveIt has not confirmed the current workcell revision')
    down = measurement.get('bed_down_mm')
    observed = measurement.get('observed_bed_down_mm')
    if (not _is_number(down) or not 0. <= down <= 260. or not isinstance(observed, dict)
            or not _is_number(observed.get(printer)) or not math.isclose(down, observed[printer], abs_tol=1e-6)):
        raise RuntimeError(f'D405 evidence has an invalid bed height for {printer}')
    matches = [entity for entity in layout.get('entities', []) if entity.get('id') == printer]
    if len(matches) != 1:
        raise RuntimeError(f'{printer} is unavailable in the applied layout')
    entity = matches[0]
    saved_down = entity.get('state', {}).get('bed_down_mm')
    if not _is_number(saved_down) or not 0. <= saved_down <= 260. or abs(saved_down - down) > BED_AGREEMENT_MM:
        raise RuntimeError(f'{printer} measured bed height differs from MoveIt; synchronize the bed')
    transform = np.asarray(entity['world_transform'], dtype=float)
    measured_transform = np.asarray(measurement.get('printer_world_transform'), dtype=float)
    if (transform.shape != (4, 4) or not np.isfinite(transform).all()
            or not np.allclose(transform[3], [0, 0, 0, 1], atol=1e-6, rtol=0)
            or not np.allclose(transform[:3, 2], [0, 0, 1], atol=1e-6, rtol=0)
            or not np.allclose(transform[:3, :3].T @ transform[:3, :3], np.eye(3), atol=1e-6, rtol=0)
            or not np.isclose(np.linalg.det(transform[:3, :3]), 1., atol=1e-6, rtol=0)):
        raise ValueError(f'Invalid horizontal support frame for {printer}')
    if measured_transform.shape != (4, 4) or not np.allclose(transform, measured_transform, atol=1e-6, rtol=0):
        raise RuntimeError(f'{printer} frame changed after the D405 measurement')
    bed = offset(transform, [0., BED_CENTER_Y, (BED_ZERO_MM - down) / 1000.])
    return support_region(printer, Surface(bed, (BED_SIZE, BED_SIZE), revision=revision))


@dataclass(frozen=True)
class PrinterSpecimen:
    region: Region
    placement: PrinterSpecimenPlacement
    mesh_path: Path
    scale_to_m: float
    geometry: dict
    candidates: tuple

    def as_dict(self):
        return dict(schema='rebot.printer_specimen.v1', surface=self.region.surface,
                    bed_region=self.region.dump(), stl_id=self.placement.stl_id,
                    bed_xy_mm=[self.placement.x_mm, self.placement.y_mm], bed_yaw_deg=self.placement.yaw_deg,
                    print_job_id=self.placement.print_job_id, scale_to_m=self.scale_to_m,
                    geometry=self.geometry, candidate_count=len(self.candidates), candidates=[
                        dict(grasp=row.tolist(), target=target.tolist(), pre=pre.tolist())
                        for row, target, pre, _ in self.candidates])

    def marker(self):
        from moveit_motion import pose
        from visualization_msgs.msg import Marker

        marker = Marker(ns='printer_specimen', id=0, type=Marker.MESH_RESOURCE, action=Marker.ADD)
        marker.header.frame_id = 'world'
        marker.pose = pose(np.asarray(self.geometry['object_world']))
        marker.mesh_resource = self.mesh_path.as_uri()
        marker.scale.x = marker.scale.y = marker.scale.z = self.scale_to_m
        marker.color.r, marker.color.g, marker.color.b, marker.color.a = .7, .2, .8, 1.
        return marker

    def planning_scene(self, scene=None, *, side=None):
        """Create a private diff with the same box and grasp contacts as the pick planner."""
        from moveit_msgs.msg import AllowedCollisionEntry, CollisionObject, PlanningScene
        from shape_msgs.msg import SolidPrimitive
        from moveit_motion import pose
        from rebot_vr_mock.gripper_assets import contact_names, payload_attachments
        from specimen_reset import SPECIMEN

        if side not in (None, 'left', 'right'):
            raise ValueError('Unknown gripper side')
        if scene is not None and payload_attachments(scene.robot_state):
            raise RuntimeError('A specimen is already attached')
        obj = CollisionObject(id=SPECIMEN, operation=CollisionObject.ADD)
        obj.header.frame_id = 'world'
        obj.pose.orientation.w = 1.
        obj.primitives = [SolidPrimitive(type=SolidPrimitive.BOX, dimensions=self.geometry['dimensions_m'])]
        obj.primitive_poses = [pose(np.asarray(self.geometry['box_world']))]
        diff = PlanningScene(is_diff=True)
        diff.robot_state.is_diff = True
        diff.world.collision_objects = [obj]
        if scene is not None:
            diff.allowed_collision_matrix = copy.deepcopy(scene.allowed_collision_matrix)
        if side is not None:
            acm = diff.allowed_collision_matrix
            contacts = contact_names(('left', 'right'))
            for name in (SPECIMEN, *contacts):
                if name not in acm.entry_names:
                    acm.entry_names.append(name)
                    for row in acm.entry_values:
                        row.enabled.append(False)
                    acm.entry_values.append(AllowedCollisionEntry(enabled=[False] * len(acm.entry_names)))
            index = acm.entry_names.index(SPECIMEN)
            for name in contacts:
                contact = acm.entry_names.index(name)
                allowed = name.startswith(side + '_')
                acm.entry_values[index].enabled[contact] = acm.entry_values[contact].enabled[index] = allowed
        return diff


def build_printer_specimen(library, region, placement, joints=None):
    """Generate geometric grasp candidates for an already validated bed region."""
    if region.surface not in PRINTERS or region.circle or not np.allclose(region.dimensions, BED_SIZE):
        raise ValueError('The specimen requires a registered X2D print bed region')
    path = library.mesh_path(placement.stl_id).resolve()
    item = next((asset for asset in library.list()['items'] if asset['id'] == placement.stl_id), None)
    if item is None:
        raise FileNotFoundError('Unknown STL model')
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != item['sha256']:
        raise ValueError('Registered specimen STL hash differs from its catalog entry')
    scale = item['scale_to_m']
    values = (coordinate for facet in _facets(data) for coordinate in facet[3:])
    vertices = np.fromiter(values, dtype=float, count=item['triangles'] * 9).reshape(-1, 3) * scale
    bounds = np.array([vertices.min(axis=0), vertices.max(axis=0)])

    model_to_bed = _rotation2(placement.yaw_deg)
    oriented = vertices[:, :2] @ model_to_bed.T
    footprint_center = (oriented.min(axis=0) + oriented.max(axis=0)) / 2.
    bed_xy = np.array([placement.x_mm, placement.y_mm]) / 1000. - footprint_center
    bed_rotation = region.rotation()
    world = np.eye(4)
    world[:2, :2] = bed_rotation @ model_to_bed
    world[:2, 3] = [region.x, region.y] + bed_rotation @ bed_xy
    world[2, 3] = region.z - bounds[0, 2]
    world, _ = table_supported_pose(world, bounds, table_z=region.z)
    geometry = model_geometry(world, bounds, table_z=region.z)
    if not region.contains_xy(np.array(geometry['corners_world'])).all():
        raise ValueError('Specimen collision envelope extends beyond the printable area')

    candidates = []
    for option in model_candidates(world, bounds, region=region):
        target, pre = np.asarray(option['target']), np.asarray(option['pre'])
        grasp = display_grasp(0., option['width_m'], target[:3, :3], target[:3, 3])
        candidates.append((grasp, target, pre, dict(joints or {})))
    return PrinterSpecimen(region, placement, path, scale, geometry, tuple(candidates))


def prepare_printer_specimen(node, placement, joints, *, measurement_path, root=ROOT):
    """Resolve the model and verify its support against the current ROS scene."""
    from grasp_support_scene import validate_support_scene

    layout = read_json(root / '.runtime/workcell-scene/layout.json')
    measurement = read_json(measurement_path)
    applied = read_json(root / '.runtime/workcell-scene/moveit-status.json')
    region = measured_printer_region(node.region.surface, layout, measurement, applied)
    if layout['revision'] != node.surface_revision:
        raise RuntimeError('Printer bed layout changed while preparing the specimen')
    scene = node.route_scene()
    validate_support_scene(scene, region)
    return build_printer_specimen(node.stls, region, placement, joints)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--library', required=True, type=Path)
    parser.add_argument('--printer', required=True, choices=PRINTERS)
    parser.add_argument('--stl-id', required=True)
    parser.add_argument('--layout', required=True, type=Path)
    parser.add_argument('--measurement', required=True, type=Path)
    parser.add_argument('--moveit-status', required=True, type=Path)
    parser.add_argument('--x-mm', type=float, default=0.)
    parser.add_argument('--y-mm', type=float, default=0.)
    parser.add_argument('--yaw-deg', type=float, default=0.)
    parser.add_argument('--as-of', type=float, help='Recorded UNIX time for offline replay')
    args = parser.parse_args(argv)
    try:
        layout, measurement, moveit = [json.loads(path.read_text()) for path in
                                       (args.layout, args.measurement, args.moveit_status)]
        region = measured_printer_region(args.printer, layout, measurement, moveit, now=args.as_of)
        placement = PrinterSpecimenPlacement(args.stl_id, args.x_mm, args.y_mm, args.yaw_deg)
        specimen = build_printer_specimen(StlLibrary(args.library), region, placement)
        print(json.dumps(dict(specimen.as_dict(), layout_revision=layout['revision']), allow_nan=False, indent=2))
    except (OSError, RuntimeError, ValueError) as exc:
        parser.exit(1, f'{exc}\n')


if __name__ == '__main__':
    main()
