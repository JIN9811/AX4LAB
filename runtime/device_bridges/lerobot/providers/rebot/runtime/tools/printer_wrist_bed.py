#!/usr/bin/env python3
"""Preview exterior X2D wrist viewpoints and replay saved D405 bed observations."""
import argparse
import copy
from dataclasses import dataclass
from functools import lru_cache
import json
import math
import os
from pathlib import Path
import sys as _path_sys
_path_sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rebot_paths import resolve_paths
_rebot_paths = resolve_paths()
import sys
import time

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if __name__ == '__main__':
    sys.path.insert(0, str(ROOT/'src/rebot_vr_mock'))

from grasp_bed_refresh import apply_bed_measurement, require_moveit_revision
from grasp_search_surfaces import BED_CENTER_Y, BED_SIZE, BED_ZERO_MM, PRINTERS, read_json
from rebot_vr_mock.grasp_geometry import CAMERA_SERIALS


from printer_clearance import FRONT_Y

TCP_STANDOFFS = (.075, .095, .068)
TCP_HEIGHT_ABOVE_BED = .140
OBSERVATION_CLEARANCE_M = .055
BURST_SECONDS = 8.
SCHEMA = 'rebot.printer_wrist_bed.v1'
ARM_JOINTS = tuple(f'{side}_joint{i}' for side in CAMERA_SERIALS for i in range(1, 7))


def _rigid(value):
    pose = np.asarray(value, dtype=float)
    if (pose.shape != (4, 4) or not np.isfinite(pose).all()
            or not np.allclose(pose[3], [0., 0., 0., 1.])
            or not np.allclose(pose[:3, :3].T @ pose[:3, :3], np.eye(3), atol=1e-6)
            or not np.isclose(np.linalg.det(pose[:3, :3]), 1.)):
        raise ValueError('Invalid rigid world transform')
    return pose


def _printer(layout, name):
    if name not in PRINTERS or type(layout.get('revision')) is not int or layout['revision'] < 0:
        raise ValueError('A registered printer and workcell layout revision are required')
    entities = [e for e in layout.get('entities', ()) if e['id'] == name]
    if len(entities) != 1:
        raise ValueError(f'{name} is missing from the registered workcell')
    entity = entities[0]
    pose = _rigid(entity.get('world_transform'))
    down = entity.get('state', {}).get('bed_down_mm')
    if not np.allclose(pose[:3, 2], [0., 0., 1.], atol=1e-6):
        raise ValueError(f'{name} is tilted in the registered workcell')
    if type(down) not in (int, float) or not 0 <= down <= 260:
        raise ValueError(f'{name} has an invalid saved bed height')
    return pose, (BED_ZERO_MM - down) / 1000


@lru_cache(maxsize=2)
def nominal_tcp_camera(side):
    from xml.etree.ElementTree import fromstring
    from rebot_vr_mock.grasp_geometry import fk
    from rebot_vr_mock.model import build_model
    urdf, _ = build_model(ROOT/'src/rebot_vr_mock/vendor')
    links = fk(fromstring(urdf), {})
    return np.linalg.inv(links[side+'_tcp']) @ links[side+'_camera_color_optical_frame']


def camera_candidates(layout, printer, *, tcp_camera=None):
    """Generate upright wrist targets at the entrance using the D555 body frame."""
    body, saved_height = _printer(layout, printer)
    mount = _rigid(nominal_tcp_camera(printer.removeprefix('printer_'))
                   if tcp_camera is None else tcp_camera)
    candidates = []
    for setback in TCP_STANDOFFS:
        for x, dz, yaw in ((0., 0., 0.), (-.045, 0., 12.), (.045, 0., -12.),
                           (0., .025, 0.), (0., -.025, 0.), (-.045, .025, 5.),
                           (.045, .025, -5.), (-.045, -.025, 5.), (.045, -.025, -5.)):
            angle = math.radians(yaw)
            c, s = math.cos(angle), math.sin(angle)
            tcp = np.eye(4)
            tcp[:3, :3] = [[-s, -c, 0.], [c, -s, 0.], [0., 0., 1.]]
            tcp[:3, 3] = [x, FRONT_Y - setback, saved_height + TCP_HEIGHT_ABOVE_BED + dz]
            camera = body @ tcp @ mount
            try:
                _require_view(camera, body, None, bed_height=saved_height)
            except ValueError:
                continue
            candidates.append(camera)
    if not candidates:
        raise ValueError('The mounted camera cannot see the bed from an exterior wrist target')
    return candidates


def _require_view(camera, body, expected, *, bed_height):
    local = np.linalg.inv(body) @ camera
    x, y, z = local[:3, 3]
    forward = local[:3, 2]
    if not (abs(x) <= .14 and FRONT_Y-.245 <= y <= FRONT_Y-.100
            and .17 <= z-bed_height <= .35 and forward[1] > .65 and -.68 <= forward[2] <= -.36):
        raise ValueError('D405 does not have an exterior printer view')
    aim = local[:3, 3] + forward * (bed_height-z) / forward[2]
    if abs(aim[0]) > .14 or abs(aim[1]-BED_CENTER_Y) > .15:
        raise ValueError('D405 exterior printer view misses the bed')
    if expected is not None:
        theta = math.radians(8.)
        alignment = np.trace(expected[:3, :3].T @ camera[:3, :3])
        if np.linalg.norm(expected[:3, 3] - camera[:3, 3]) > .025 or alignment < 1 + 2*math.cos(theta):
            raise ValueError('Measured D405 pose differs from the planned exterior printer view')
    return local


def _joints(mapping):
    try:
        q = np.array([mapping[name] for name in ARM_JOINTS], dtype=float)
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError('D405 capture has incomplete joint feedback') from exc
    if not np.isfinite(q).all():
        raise ValueError('D405 capture has invalid joint feedback')
    return q


def _load_ax4lab():
    path = os.environ.get('AX4LAB_WORKCELL', str(_rebot_paths.workcell_root))
    if not (Path(path)/'height_measurement.py').is_file():
        raise RuntimeError(f'AX4LAB height measurement code is missing from {path}')
    if path not in sys.path:
        sys.path.insert(0, path)


def _fitters():
    # The live wrist worker runs on the host beside the AX4LAB fitter.
    _load_ax4lab()
    from height_measurement import bed_surface, summarize_bed
    return bed_surface, summarize_bed


def _measure_frame(folder, intrinsics, camera_local, bed_surface):
    with np.load(folder/'rgbd.npz') as frame:
        xyz, rgb, measured = (frame[key] for key in ('xyz', 'color', 'mask'))
    if (xyz.ndim != 3 or xyz.shape[-1] != 3 or rgb.shape != xyz.shape
            or measured.shape != xyz.shape[:2] or measured.dtype != np.bool_
            or np.shape(intrinsics) != (4,) or not np.isfinite(intrinsics).all()):
        raise ValueError('Invalid aligned D405 RGB-D frame or intrinsics')
    fx, fy, ppx, ppy = intrinsics
    h, w = measured.shape
    if min(fx, fy) <= 0 or not (0 <= ppx < w and 0 <= ppy < h):
        raise ValueError('Invalid D405 optical intrinsics')
    # XYZ has already been deprojected from depth aligned to the color optical
    # frame. Keep that registration and the image connectivity at half scale.
    xyz = xyz[::2, ::2]
    rgb = rgb[::2, ::2].astype(float)
    measured = measured[::2, ::2]
    red = (rgb[..., 0] > 60) & (rgb[..., 0] > 1.35*rgb[..., 1]) & (rgb[..., 0] > 1.25*rgb[..., 2])
    yy, xx = np.nonzero(measured & np.isfinite(xyz).all(axis=2) & ~red
                        & (xyz[..., 2] >= .07) & (xyz[..., 2] <= .5))
    local = xyz[yy, xx] @ camera_local[:3, :3].T + camera_local[:3, 3]
    # Trim to the printable interior so the housing, closed door, and bed rim
    # cannot supply the winning plane when the surface itself is obscured.
    # These margins are relative to the build plate, not the fixed enclosure.
    # Retain the old asymmetric crop while following its shared mesh datum.
    bed_y = local[:, 1] - BED_CENTER_Y
    inside = (abs(local[:, 0]) < .118) & (bed_y > -.122) & (bed_y < .115)
    uv = np.column_stack((xx[inside], yy[inside]))
    plane = bed_surface(local[inside], uv, np.ones(len(uv), dtype=bool), [0., 0., 0.], measured.shape)
    if plane['plane']['rms_mm'] > 1.5:
        raise ValueError('D405 bed plane residual exceeds 1.5 mm')
    # Evaluate every fitted plane at the same bed center. Median sample Z
    # shifts with occlusion on a tilted observation even when the bed is still.
    normal = np.asarray(plane['plane']['normal'])
    plane['height_above_support_mm'] = float(
        -(plane['plane']['d'] + normal[1] * BED_CENTER_Y) / normal[2] * 1000.)
    return plane


def _measure_captures(layout, printer, side, captures, *, now=None, expected_camera=None):
    """Shared optical/joint registration and fitting for saved D405 frames."""
    body, bed_height = _printer(layout, printer)
    if side not in CAMERA_SERIALS:
        raise ValueError('Unknown D405 side')
    captures = [Path(path).resolve() for path in captures]
    metadata = [json.loads((folder/'metadata.json').read_text()) for folder in captures]
    try:
        stamps = np.array([m['frame_received_time'] for m in metadata], dtype=float)
        feedback = np.array([m['feedback_time'] for m in metadata], dtype=float)
        written = np.array([m['time'] for m in metadata], dtype=float)
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError('Missing D405 frame or joint feedback time') from exc
    if not np.isfinite(stamps).all() or len(set(stamps)) != len(stamps):
        raise ValueError('Distinct D405 frame arrival times are required')
    latest = float(stamps.max())
    if np.ptp(stamps) > BURST_SECONDS or (now is not None and not 0 <= now-latest <= 5):
        raise ValueError('A fresh D405 frame burst is required')
    if len(set(feedback)) != len(feedback):
        raise ValueError('Distinct D405 joint feedback samples are required')
    if (not np.all((0 <= feedback-stamps) & (feedback-stamps <= .75))
            or not np.all((0 <= written-feedback) & (written-feedback <= 1.))
            or (now is not None and not np.all(written <= now))):
        raise ValueError('Capture lacks synchronized D405 optical and joint feedback')
    expected = _rigid(expected_camera) if expected_camera is not None else None
    observations, rejected, poses, joints = [], [], [], []
    bed_surface, _ = _fitters()
    for folder, meta, stamp in zip(captures, metadata, stamps):
        if (meta.get('side') != side or meta.get('serial') != CAMERA_SERIALS[side]
                or meta.get('frame') != side+'_camera_color_optical_frame' or meta.get('hardware_fault')):
            raise ValueError('Capture lacks synchronized D405 optical and joint feedback')
        q = _joints(meta.get('joints'))
        camera = _rigid(meta.get('world_camera'))
        local = _require_view(camera, body, expected, bed_height=bed_height)
        poses.append(camera)
        joints.append(q)
        try:
            plane = _measure_frame(folder, np.asarray(meta.get('intrinsics'), dtype=float), local, bed_surface)
        except ValueError as exc:
            rejected.append(dict(capture=str(folder), reason=str(exc)))
        else:
            observations.append(dict(capture=str(folder), timestamp=float(stamp), **plane))
    if np.ptp(joints, axis=0).max() > .01:
        raise ValueError('Arms moved between D405 bed captures')
    origin, *rest = poses
    rotation_limit = 1 + 2*math.cos(math.radians(3.))
    if any(np.linalg.norm(p[:3, 3] - origin[:3, 3]) > .012
           or np.trace(origin[:3, :3].T @ p[:3, :3]) < rotation_limit for p in rest):
        raise ValueError('D405 view moved between bed captures')
    return body, latest, observations, rejected


def _bed_reading(result, layout, printer, side, body, timestamp):
    return dict(**result, schema=SCHEMA, surface=printer, side=side, timestamp=timestamp,
                layout_revision=layout['revision'], bed_revision=layout.get('bed_revision', 0),
                printer_world_transform=body.tolist(),
                observed_bed_down_mm={printer: result['bed_down_mm']})


def measure_pickup_bed(layout, printer, side, capture, *, now=None, expected_camera=None):
    """Fit the bed in the pickup frame, without a separate calibration burst."""
    body, stamp, observations, rejected = _measure_captures(
        layout, printer, side, [capture], now=now, expected_camera=expected_camera)
    if not observations:
        raise ValueError('No reliable depth plane in D405 pickup frame: ' + rejected[0]['reason'])
    from height_measurement import height_summary
    from bed_calibration import bed_down_from_height
    height = observations[0]['height_above_support_mm']
    result = height_summary([height], minimum=1)
    result.update(height_above_support_mm=height,
                  bed_down_mm=bed_down_from_height(height, BED_ZERO_MM),
                  observations=observations, rejected_frames=rejected,
                  method='connected_depth_plane_in_printer_chamber',
                  consistency_checked=False)
    return _bed_reading(result, layout, printer, side, body, stamp)


def measure_bed(layout, printer, side, captures, *, now=None, expected_camera=None, require_consistency=True):
    """Measure one bed from a stationary burst of saved D405 capture folders.

    Pass wall-clock ``now`` in live use. Offline replay uses the latest saved
    sample as its reference time and returns the original acquisition timestamp.
    """
    captures = [Path(path).resolve() for path in captures]
    if len(captures) < 3 or len(set(captures)) != len(captures):
        raise ValueError('At least three distinct D405 captures are required')
    body, latest, observations, rejected = _measure_captures(
        layout, printer, side, captures, now=now, expected_camera=expected_camera)
    _, summarize_bed = _fitters()
    result = summarize_bed(observations, rejected)
    if len(observations) < max(3, math.ceil(.75*len(captures))):
        raise ValueError('Too few reliable depth planes in D405 printer bed captures')
    heights = [sample['height_above_support_mm'] for sample in observations]
    if require_consistency and (np.ptp(heights) > 4. or result['frame_std_mm'] > 2.):
        raise ValueError('Repeated D405 printer bed planes disagree')
    if not require_consistency:
        # Pickup retains the median coordinate correction without requiring
        # calibration-quality repeatability of this reflective bed.
        from bed_calibration import bed_down_from_height
        result['bed_down_mm'] = bed_down_from_height(result['height_mm'], BED_ZERO_MM)
        result['measurement_warnings'] = result['issues']
        result.update(accepted=True, issues=[])
    result['consistency_checked'] = require_consistency
    if not result['accepted']:
        raise ValueError('; '.join(result['issues']))
    return _bed_reading(result, layout, printer, side, body, latest)


@dataclass(frozen=True)
class PrinterObservation:
    printer: str
    side: str
    layout_revision: int
    camera: np.ndarray
    path: object
    bed_revision: int = 0
    home_path: object = None


def _checked_layout(root, printer, revision=None, bed_revision=None):
    snapshot = read_json(root/'.runtime/workcell-scene/layout.json')
    _printer(snapshot, printer)
    if (revision is not None and snapshot['revision'] != revision
            or bed_revision is not None and snapshot.get('bed_revision',0) != bed_revision):
        raise RuntimeError('Printer workcell changed; plan the wrist view again')
    require_moveit_revision(root, snapshot['revision'], printer, bed_revision=snapshot.get('bed_revision',0))
    return snapshot


class _PrinterPlanningView:
    """Bind the existing MTC planner to the saved bed collision geometry."""
    def __init__(self, node, root, printer, layout):
        from grasp_surface_selection import support_region
        from grasp_search_surfaces import Surface, offset
        self.node, self.root, self.printer, self.revision = node, root, printer, layout['revision']
        self.bed_revision = layout.get('bed_revision',0)
        body, height = _printer(layout, printer)
        self.region = support_region(printer, Surface(offset(body, [0., BED_CENTER_Y, height]), (BED_SIZE, BED_SIZE)))

    def __getattr__(self, name):
        return getattr(self.node, name)

    def require_current_surface(self):
        _checked_layout(self.root, self.printer, self.revision, self.bed_revision)


def exterior_scene(scene, layout):
    """Keep all robot links and attached tooling outside the printer volumes during imaging."""
    from moveit_msgs.msg import CollisionObject
    from shape_msgs.msg import SolidPrimitive
    from moveit_motion import pose
    scene = copy.copy(scene)
    scene.world = copy.copy(scene.world)
    scene.world.collision_objects = list(scene.world.collision_objects)
    for entity in layout['entities']:
        name = entity['id']
        if name not in PRINTERS:
            continue
        body, _ = _printer(layout, name)
        # The imported X2D enclosure measures 395.6 × 470.3 × 704 mm.
        # Include the opening and a stand-off beyond its rim. The base sits
        # on the furniture mesh, below the active observation volume.
        low = np.array([-.1978-OBSERVATION_CLEARANCE_M, FRONT_Y-OBSERVATION_CLEARANCE_M, .020])
        high = np.array([.1978+OBSERVATION_CLEARANCE_M, .2305+OBSERVATION_CLEARANCE_M, .704+OBSERVATION_CLEARANCE_M])
        box = np.eye(4)
        box[:3, 3] = (low + high) / 2
        guard = CollisionObject(id=f'{name}_observation_keepout', operation=CollisionObject.ADD)
        guard.header.frame_id = 'world'
        guard.primitives = [SolidPrimitive(type=SolidPrimitive.BOX, dimensions=(high-low).tolist())]
        guard.primitive_poses = [pose(body @ box)]
        scene.world.collision_objects.append(guard)
    return scene


def plan_observation(node, printer, *, root=ROOT, physical=True, scaling=None, alignment=False):
    """Plan both the exterior wrist view and its empty home return."""
    from grasp_mtc_bridge import _pose
    from graspnet_mtc_pick import plan_segments
    from grasp_pick import other_arm
    layout = _checked_layout(root, printer)
    planning_view = _PrinterPlanningView(node, root, printer, layout)
    node.assert_scan_empty()
    _, joints = node.state(physical)
    node.pick_right = {name: value for name, value in joints.items() if name.startswith(other_arm(node)+'_')}
    cameras = camera_candidates(layout, printer, tcp_camera=node.tcp_camera)
    if alignment:
        # Aim at the center of both entrance uprights from the same nominal
        # exterior optical pose for either printer, following its measured yaw.
        body, height = _printer(layout, printer)
        c, s = math.cos(math.radians(30.84)), math.sin(math.radians(30.84))
        view = body @ np.array([[1.,0.,0.,0.], [0.,-s,c,-.425],
                                [0.,-c,-s,height+.275], [0.,0.,0.,1.]])
        _require_view(view, body, None, bed_height=height)
        cameras = [view, *cameras]
    inverse_mount = np.linalg.inv(_rigid(node.tcp_camera))
    targets = [dict(index=i, target=_pose(camera @ inverse_mount)) for i, camera in enumerate(cameras)]
    node.phase = 'PRINTER_OBSERVATION_PLANNING'
    options = {}
    if scaling is not None:
        options.update(joint_velocity_scale=scaling[0], joint_acceleration_scale=scaling[1])
    scene = exterior_scene(node.route_scene(), layout)
    if physical:
        scene.robot_state = node.pick_live_start(copy.deepcopy(scene.robot_state))
    index, (path, home_path) = plan_segments(planning_view, 'observe', candidates=targets, return_home=True, publish_path=not physical,
        scene_override=scene, measured_start=None if physical else joints, **options)
    if type(index) is not int or not 0 <= index < len(cameras):
        raise RuntimeError('Unexpected MTC printer viewpoint')
    _, after = node.state(physical)
    if np.max(abs(_joints(after) - _joints(joints))) > .01:
        raise RuntimeError('Robot moved during printer view planning')
    planning_view.require_current_surface()
    node.phase = 'PRINTER_OBSERVATION_PLANNED'
    node.detail = f'Planned exterior wrist view of {printer}'
    node.log('MTC_PRINTER_OBSERVATION_PLANNED', printer=printer, revision=layout['revision'], viewpoint=index)
    return PrinterObservation(printer, node.side, layout['revision'], cameras[index], path,
                              layout.get('bed_revision',0), home_path)


def observe_bed(node, observation, *, root=ROOT, check=None, require_consistency=True):
    """Gather stationarity-checked D405 captures at an already reached exterior view."""
    from specimen_observation import capture_frame
    printer, side, revision = observation.printer, observation.side, observation.layout_revision
    if node.side != side:
        raise RuntimeError('Selected camera changed after printer view planning')
    layout = _checked_layout(root, printer, revision, observation.bed_revision)
    node.phase = 'PRINTER_BED_MEASURING'
    node.detail = f'Measuring {printer} bed with the {side} D405'
    check = check or node.pick_check
    _, before = check()
    folders = []
    for index in range(3):
        folder = node.run_dir/f'printer-bed-{index}'
        meta = capture_frame(node, side, folder)
        _, after = check()
        if np.ptp([_joints(before), _joints(meta['joints']), _joints(after)], axis=0).max() > .01:
            raise RuntimeError('Arms moved while measuring printer bed')
        folders.append(folder)
    reading = measure_bed(layout, printer, side, folders, now=time.time(), expected_camera=observation.camera,
                          require_consistency=require_consistency)
    _checked_layout(root, printer, revision, observation.bed_revision)
    check()
    return reading


def refresh_observed_bed(node, observation, *, root=ROOT, require_consistency=True):
    """Measure in place and explicitly apply the result via AX4LAB's checked writer."""
    reading = observe_bed(node, observation, root=root, require_consistency=require_consistency)
    return apply_observed_bed(node, reading, root=root)


def apply_observed_bed(node, reading, *, root=ROOT):
    """Apply an already captured bed measurement without acquiring another frame."""
    path = node.run_dir/'printer-bed-measurement.json'
    path.write_text(json.dumps(reading, indent=2, allow_nan=False))
    writer = getattr(node, 'apply_bed_measurement', apply_bed_measurement)
    applied = writer(root, reading, check=node.pick_check)
    reading['applied_layout_revision'] = applied['revision']
    reading['applied_bed_revision'] = applied['bed_revision']
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(reading, indent=2, allow_nan=False))
    temporary.replace(path)
    return {**reading, **applied}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--layout', required=True, type=Path, help='Saved AX4LAB scene or layout JSON')
    parser.add_argument('--printer', required=True, choices=PRINTERS)
    parser.add_argument('--side', choices=tuple(CAMERA_SERIALS), help='D405 camera used for capture replay')
    parser.add_argument('--capture', action='append', default=[], type=Path,
                        help='Saved D405 folder with metadata.json and rgbd.npz. Repeat for each exposure.')
    parser.add_argument('--output', type=Path, help='Output JSON file. Defaults to standard output.')
    args = parser.parse_args(argv)
    if args.capture and args.side is None:
        parser.error('--capture requires --side')
    try:
        layout = json.loads(args.layout.read_text())
        if layout.get('schema') == 'ax4lab.layout.v1':
            _load_ax4lab()
            from layout import transforms
            world = transforms(layout)
            for entity in layout['entities']:
                entity['world_transform'] = world[entity['id']].tolist()
        if args.capture:
            result = measure_bed(layout, args.printer, args.side, args.capture)
        else:
            result = dict(schema='rebot.printer_wrist_viewpoints.v1', surface=args.printer,
                          layout_revision=layout['revision'])
        result['camera_candidates'] = [camera.tolist() for camera in camera_candidates(layout, args.printer)]
        serialized = json.dumps(result, indent=2, allow_nan=False) + '\n'
        if args.output is None:
            print(serialized, end='')
        else:
            args.output.write_text(serialized)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
