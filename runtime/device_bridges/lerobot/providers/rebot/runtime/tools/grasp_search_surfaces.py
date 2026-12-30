"""World-space support geometry shared by the overhead tracker and wrist planner."""
import json
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from rebot_vr_mock.utm_live import fresh_timestamp


NAMES = ('table', 'utm_platen', 'scale_pan', 'printer_left', 'printer_right')
PRINTERS = NAMES[3:]
# AX4LAB X2D model's bed_z joint, printable area and negative-Z travel.
def load_bed_kinematics(path=None):
    path = Path(path) if path is not None else Path(__file__).resolve().parents[1] / 'assets/ax4lab-scene/printer-kinematics.json'
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        # Compatibility with older workcells that predate the shared datum file.
        return {'bed_center_y_m': -.010, 'bed_zero_surface_height_mm': 342.2, 'bed_size_m': .256}


_BED_KINEMATICS = load_bed_kinematics()
BED_CENTER_Y = float(_BED_KINEMATICS['bed_center_y_m'])
BED_ZERO_MM = float(_BED_KINEMATICS['bed_zero_surface_height_mm'])
BED_SIZE = float(_BED_KINEMATICS['bed_size_m'])
TRACKED_HEIGHT = .120


@dataclass
class Surface:
    pose: np.ndarray
    size: tuple
    circle: bool = False
    ceiling: float = TRACKED_HEIGHT

    revision: int | None = None
    clearance_m: float | None = None
    retained_gap: bool = False

    def contains(self, world):
        local = (world - self.pose[:3, 3]) @ self.pose[:3, :3]
        xy = local[..., :2] / (np.array(self.size) / 2)
        inside = (xy**2).sum(axis=-1) <= 1 if self.circle else (abs(xy) <= 1).all(axis=-1)
        return inside & (local[..., 2] > .006) & (local[..., 2] < self.ceiling)

    def outline(self):
        if self.circle:
            theta = np.linspace(0, 2*np.pi, 49)
            xy = np.column_stack((np.cos(theta), np.sin(theta)))
        else:
            xy = np.array([[-1,-1], [1,-1], [1,1], [-1,1], [-1,-1]])
        local = np.column_stack((xy * (np.array(self.size)/2), np.zeros(len(xy))))
        return local @ self.pose[:3,:3].T + self.pose[:3,3]


def offset(pose, xyz):
    result = pose.copy()
    result[:3,3] += pose[:3,:3] @ xyz
    return result


def read_json(path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def bed_entities(layout):
    return {e['id']: np.asarray(e['world_transform'], float) for e in layout.get('entities', [])
            if e['id'] in PRINTERS}


def search_surfaces(layout, live, bed_down, table_size, now, unconfirmed=(), *, allow_retained_utm=False,
                    use_applied_utm=False):
    entities = {e['id']:e for e in layout.get('entities', [])}
    surfaces = {}
    bench = np.array(entities.get('bench', {}).get('world_transform', np.eye(4)), float)
    length, width = table_size
    board = entities.get('foamboard')
    if board:
        # The 5 mm divider spans the wood top at the edge of the raised desk.
        relative = np.linalg.inv(bench) @ np.array(board['world_transform'])
        if abs(relative[0,0]) > .999 and abs(relative[1,3]) < .005 and 0 < relative[0,3] < length:
            length = relative[0,3] - .0025
    surfaces['table'] = Surface(offset(bench, [length/2,0,0]), (length, width))
    current = layout.get('revision') is not None and 0 <= now - live.get('timestamp',0) < 5
    for name, key, diameter in [('utm_platen','utm',.148), ('scale_pan','scale',.130)]:
        device = live.get(key) or {}
        if layout.get('revision') is None or device.get('layout_revision') != layout['revision']:
            continue
        # The worker can retain only the last UTM geometry installed in this
        # layout. All other telemetry, including scale updates, still expires.
        if not current and not (use_applied_utm and key == 'utm' and 0 < live.get('timestamp', 0) <= now):
            continue
        retained_gap = key == 'utm' and (not current or (device.get('mode') == 'serial' and (
            device.get('serial_connected') is not True
            or ('serial_received_at' in device and not fresh_timestamp(device['serial_received_at'], now))
        )))
        if key == 'utm' and (not device.get('applied') or retained_gap and not allow_retained_utm):
            continue
        contacts = device.get('contacts') or {}
        center = contacts.get('lower') if key == 'utm' else device.get('pan_surface_estimated')
        if np.shape(center) != (3,) or not np.isfinite(center).all():
            continue
        ceiling = TRACKED_HEIGHT
        clearance = None
        if key == 'utm':
            upper = contacts.get('upper')
            if np.shape(upper) != (3,) or not np.isfinite(upper).all():
                continue
            clearance = float(upper[2]-center[2])
            ceiling = min(ceiling, clearance)
        if ceiling > .006:
            pose = np.eye(4)
            pose[:3,3] = center
            surfaces[name] = Surface(pose, (diameter,diameter), True, ceiling,
                                     clearance_m=clearance, retained_gap=retained_gap)
    if 'scale_pan' not in surfaces and 'scale' in entities:
        # CAS pan centre and upper face relative to the registered scale body.
        pan = offset(np.asarray(entities['scale']['world_transform'],float), [.043,0,.083])
        surfaces['scale_pan'] = Surface(pan,(.130,.130),circle=True)
    for name, pose in bed_entities(layout).items():
        if name in unconfirmed:
            continue
        down = bed_down.get(name, entities[name].get('state',{}).get('bed_down_mm'))
        if isinstance(down,(int,float)) and 0 <= down <= 260:
            center = offset(pose, [0, BED_CENTER_Y, (BED_ZERO_MM-down)/1000])
            surfaces[name] = Surface(center, (BED_SIZE,BED_SIZE))
    for surface in surfaces.values():
        surface.revision = layout.get('revision')
    return surfaces


def display_surfaces(surfaces, layout, utm_kinematics):
    """Show the fixed lower face even when the upper clearance is unknown."""
    if 'utm_platen' in surfaces:
        return surfaces
    for entity in layout.get('entities', []):
        if entity['id'] == 'utm':
            lower = offset(np.asarray(entity['world_transform'],float),
                           [0,utm_kinematics['frame_y_offset'],utm_kinematics['lower_surface_z']])
            return {**surfaces,'utm_platen':Surface(lower,(.148,.148),circle=True,ceiling=0.)}
    return surfaces


def load_surfaces(root: Path, *, allow_retained_utm=False):
    scene = root/'.runtime/workcell-scene'
    layout = read_json(scene/'layout.json')
    live = read_json(scene/'live.json')
    tracker = read_json(root/'.runtime/grasp-search/tracking-surfaces.json')
    now = time.time()
    unconfirmed = ()
    if (tracker.get('layout_revision') == layout.get('revision')
            and tracker.get('bed_revision',0) == layout.get('bed_revision',0)
            and 0 <= now-tracker.get('timestamp',0) < 5):
        unconfirmed = tracker.get('unconfirmed_beds', ())
    table = json.loads((root/'src/rebot_vr_mock/config/workcell.json').read_text())['table']
    return search_surfaces(layout, live, {}, (table['depth_m'],table['width_m']), now, unconfirmed,
                           allow_retained_utm=allow_retained_utm, use_applied_utm=allow_retained_utm)


class BedHeights:
    """Keep the two bed axes independent; invalidate samples on a layout change."""
    def __init__(self):
        self.revision = None
        self.down = {}
        self.samples = {name:deque(maxlen=3) for name in PRINTERS}
        self.last_seen = {}
        self.pending = set()

    def reset(self, revision):
        if revision != self.revision:
            self.revision = revision
            self.down.clear()
            self.last_seen.clear()
            self.pending.clear()
            for values in self.samples.values():
                values.clear()

    def observe(self, measurements, expected=None):
        now = time.monotonic()
        for name, samples in self.samples.items():
            value = measurements.get(name)
            if value is None or not 0 <= value <= 260:
                samples.clear()
            else:
                previous = self.down.get(name, (expected or {}).get(name))
                if previous is not None and abs(previous-value)>4:
                    self.pending.add(name)
                samples.append(value)
                if len(samples) == 3 and np.ptp(samples) <= 4 and np.std(samples) <= 2:
                    value = float(np.median(samples))
                    if abs(self.down.get(name,-1000)-value) > 2:
                        self.down[name] = value
                    self.last_seen[name] = now
                    self.pending.discard(name)
            if now-self.last_seen.get(name,now) > 15:
                last = self.down.pop(name,None)
                baseline = (expected or {}).get(name)
                if last is not None and baseline is not None and abs(last-baseline)>2:
                    self.pending.add(name)

    def fresh(self):
        now = time.monotonic()
        return {name:value for name,value in self.down.items()
                if name not in self.pending and now-self.last_seen.get(name,-1000) < 3}


class RedFrame:
    def __init__(self, labels, points):
        self.labels = labels
        self.points = points

    def specimen(self, surface):
        keep = surface.contains(self.points)
        labels = self.labels[keep]
        ids = np.flatnonzero(np.bincount(labels) >= 45)
        return self.points[keep][labels == ids[0]] if len(ids)==1 else np.empty((0,3))


class CameraGrid:
    def __init__(self, intr):
        import cv2
        y,x = np.indices((intr.height,intr.width),dtype=np.float32)
        k = np.array([[intr.fx,0,intr.ppx],[0,intr.fy,intr.ppy],[0,0,1]])
        rays = cv2.undistortPoints(np.stack((x,y),-1).reshape(-1,1,2), k, np.asarray(intr.coeffs,float))
        self.rays = np.dstack((rays.reshape(*y.shape,2), np.ones_like(x)))

    def red_points(self, rgb, depth, scale, transform):
        import cv2
        hsv = cv2.cvtColor(rgb,cv2.COLOR_RGB2HSV)
        red = ((hsv[:,:,0]<=8)|(hsv[:,:,0]>=170)) & (hsv[:,:,1]>=95) & (hsv[:,:,2]>60)
        # Segment in RGB as in the overhead capture. Missing depth pixels
        # should remove samples without splitting one specimen into two.
        _, labels = cv2.connectedComponents(red.astype(np.uint8))
        y,x = np.nonzero(red & (depth>0))
        points = self.rays[y,x] * (depth[y,x,None] * scale)
        return RedFrame(labels[y,x], points @ transform[:3,:3].T + transform[:3,3])

    def measure_beds(self, rgb, depth, scale, transform, poses):
        # Use the same connected horizontal plane fitter as AX4LAB calibration.
        from height_measurement import bed_surface
        stride = 2
        d = depth[::stride,::stride]
        rays = self.rays[::stride,::stride]
        color = rgb[::stride,::stride].astype(float)
        red = (color[...,0]>60)&(color[...,0]>1.35*color[...,1])&(color[...,0]>1.25*color[...,2])
        y,x = np.nonzero((d>0)&~red)
        world = (rays[y,x] * (d[y,x,None]*scale)) @ transform[:3,:3].T + transform[:3,3]
        observed = {}
        for name, pose in poses.items():
            local = (world - pose[:3,3]) @ pose[:3,:3]
            # Calibration observes the exposed front strip under the housing;
            # its aperture includes the lip outside the printable square.
            inside = (abs(local[:,0]) < .16) & (local[:,1] > -.215) & (local[:,1] < .12)
            uv = np.column_stack((x[inside],y[inside]))
            try:
                # Preserve a visible endpoint despite bounded camera/depth bias.
                # Visual samples clamp to travel; BedHeights still rejects these
                # out-of-travel readings for saved planning/collision updates.
                try:
                    plane = bed_surface(local[inside], uv, np.ones(len(uv),bool), [0,0,0], d.shape)
                except ValueError:
                    plane = bed_surface(local[inside], uv, np.ones(len(uv),bool), [0,0,0], d.shape,
                        height_range_m=((BED_ZERO_MM-260)/1000-.020, BED_ZERO_MM/1000+.020))
                observed[name] = BED_ZERO_MM - plane['height_above_support_mm']
            except ValueError:
                continue
        return observed
