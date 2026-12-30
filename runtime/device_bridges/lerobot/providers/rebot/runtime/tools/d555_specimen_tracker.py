"""Track red specimens on the five registered AX4LAB work surfaces."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
import sys
import time
from pathlib import Path
import sys as _path_sys
_path_sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rebot_paths import resolve_paths
_rebot_paths = resolve_paths()

import cv2
import numpy as np

from rebot_vr_mock.bed_visual import BedVisualSamples
from rebot_vr_mock.skill_camera import CameraTap
from grasp_search_surfaces import (BedHeights, CameraGrid, NAMES, PRINTERS, bed_entities, display_surfaces,
                                    read_json, search_surfaces)

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / '.runtime/grasp-search'
SERIAL = '262522301213'
D555_TOPIC = '/grasp_search/d555_tracking'


D555_ADDRESS = '192.168.11.70'


def interface_index(address):
    """Linux ifindex changes when a USB NIC returns with the same name and IP."""
    import fcntl
    import socket
    import struct
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            for index, name in socket.if_nameindex():
                try:
                    # SIOCGIFADDR, struct ifreq.ifr_addr.sin_addr
                    result = fcntl.ioctl(sock, 0x8915, struct.pack('256s', name.encode()))
                except OSError:
                    continue
                if socket.inet_ntoa(result[20:24]) == address:
                    return index
    except OSError:
        pass
    return None


class Discovery:
    """Discard process-wide SDK state only on loss of a known stream or NIC."""
    def __init__(self, index):
        self.index = index
        self.streaming = False
        self.failures = 0

    def frame(self):
        self.streaming = True
        self.failures = 0

    def failed(self, index):
        self.failures += 1
        if index is None:
            return False
        # An unavailable camera on an unchanged interface keeps polling in place.
        return index != self.index or (self.streaming and self.failures >= 2)


def refresh_discovery(enabled):
    # Reuse the existing PID, command line and process lock ownership. No second
    # camera client. A concurrent track-stop takes precedence over recovery.
    if enabled.is_file():
        os.execv(sys.executable, [sys.executable, *sys.argv])


class Registration:
    # Reference points spanning the bench, printers and UTM. Compare poses in
    # world metres so an orientation change at the edges also counts.
    REFERENCES = np.array([[0.,0.,0.], [.95,.45,.55], [.95,-.45,.55],
                           [-.4,.45,0.], [-.4,-.45,0.]])

    def __init__(self):
        self.transform = None
        self.candidate = None
        self.drift = None
        self.drift_samples = 0
        self.updates = 0
        self.shift_mm = 0.
        self.ready = False

    @classmethod
    def distance(cls, old, new):
        optical = (cls.REFERENCES - old[:3,3]) @ old[:3,:3]
        projected = optical @ new[:3,:3].T + new[:3,3]
        return np.linalg.norm(projected - cls.REFERENCES, axis=1).max()

    def observe(self, measured):
        # Use the existing table fits. A small persistent shift can move the
        # target while each individual fit remains inside the 4 mm noise band.
        if measured is None or measured.shape != (4, 4) or not np.isfinite(measured).all():
            self.candidate = self.drift = None
            self.drift_samples = 0
            self.ready = False
            return
        shift = self.distance(self.transform, measured) if self.transform is not None else None
        if shift is not None and shift <= .004:
            self.candidate = None
            self.ready = True
            if shift <= .002:
                self.drift = None
                self.drift_samples = 0
                return
            if self.drift is None or self.distance(self.drift, measured) > .001:
                self.drift, self.drift_samples = measured, 1
                return
            self.drift_samples += 1
            if self.drift_samples < 3:
                return
        elif shift is not None and (self.candidate is None or self.distance(self.candidate, measured) > .004):
            self.drift, self.drift_samples = None, 0
            self.candidate = measured
            self.ready = False
            return
        if shift is not None:
            self.updates += 1
            self.shift_mm = round(float(shift)*1000, 3)
        self.transform = measured
        self.drift = self.candidate = None
        self.drift_samples = 0
        self.ready = True


class PreviewPoints:
    """Stabilize the displayed center of measured points on each surface."""
    def __init__(self):
        self.centers = {}
        self.epoch = None

    def update(self, clouds, *, epoch=None):
        if self.epoch != epoch:
            self.centers.clear()
            self.epoch = epoch
        centers, display = {}, {}
        for name, points in clouds.items():
            if not len(points):
                continue
            center = np.median(points, axis=0)
            previous = self.centers.get(name)
            if previous is not None and np.linalg.norm(center - previous) <= .006:
                centers[name] = previous + .35 * (center - previous)
                display[name] = points + (centers[name] - center)
            else:
                centers[name] = center
                display[name] = points
        self.centers = centers
        return display


def table_transform(rs, profile, rgb, color, depth):
    # Share the workcell's measured table-plane and three-edge registration.
    from table_alignment import align_table
    pc = rs.pointcloud()
    pc.map_to(color)
    points = pc.calculate(depth)
    intr = color.profile.as_video_stream_profile().get_intrinsics()
    extr = profile.get_stream(rs.stream.depth).get_extrinsics_to(profile.get_stream(rs.stream.color))
    data = dict(rgb=rgb, xyz_m=np.asarray(points.get_vertices()).view(np.float32).reshape(-1,3),
                uv=np.asarray(points.get_texture_coordinates()).view(np.float32).reshape(-1,2))
    meta = dict(intrinsics={key:getattr(intr,key) for key in ('fx','fy','ppx','ppy','coeffs')},
                depth_to_color=dict(rotation=extr.rotation,translation=extr.translation))
    return align_table(data,meta)['world_from_color']


def track():
    import rclpy
    import pyrealsense2 as rs
    from geometry_msgs.msg import Point
    from visualization_msgs.msg import Marker, MarkerArray
    from rclpy.duration import Duration
    cv2.setNumThreads(1)
    sys.path.insert(0,os.environ.get('AX4LAB_WORKCELL', str(_rebot_paths.workcell_root)))
    import table_alignment  # Fail at startup if the workcell package is unavailable.
    rclpy.init()
    node = rclpy.create_node('d555_specimen_tracker')
    # Keep live D555 points separate from the search display's DELETEALL messages.
    from rclpy.qos import QoSProfile, DurabilityPolicy
    pub = node.create_publisher(MarkerArray, D555_TOPIC,
                                QoSProfile(depth=1,durability=DurabilityPolicy.TRANSIENT_LOCAL))
    # D555 is a DDS device. Never enumerate/open USB wrists owned by D405 workers.
    settings = {'device-mask':int(rs.product_line.sw_only)|int(rs.product_line.D500),
                'dds':{'enabled':True,'udp':{'whitelist':[D555_ADDRESS]}}}
    discovery = Discovery(interface_index(D555_ADDRESS))
    config = rs.config()
    config.enable_device(SERIAL)
    for stream,fmt in [(rs.stream.color,rs.format.rgb8),(rs.stream.depth,rs.format.z16)]:
        config.enable_stream(stream,896,504,fmt,30)
    enabled = OUT/'tracking.enabled'
    colors = [(0.2,.8,.95),(.97,.6,.18),(.55,.9,.35),(.64,.5,.95),(.96,.42,.70)]
    def emit(surfaces, clouds):
        markers = []
        stamp = node.get_clock().now().to_msg()
        for index,name in enumerate(NAMES):
            for namespace, kind in [('d555_search_surfaces',Marker.LINE_STRIP),('d555_live_specimen',Marker.POINTS)]:
                marker = Marker()
                marker.header.frame_id = 'world'
                marker.header.stamp = stamp
                marker.ns, marker.id, marker.type = namespace, index, kind
                marker.pose.orientation.w = 1.
                marker.lifetime = Duration(seconds=1.5).to_msg()
                if kind == Marker.LINE_STRIP:
                    xyz = surfaces[name].outline() if name in surfaces else []
                    marker.scale.x = .002
                    marker.color.r,marker.color.g,marker.color.b = colors[index]
                else:
                    xyz = clouds.get(name, [])
                    xyz = xyz[::max(1,(len(xyz)+799)//800)]
                    marker.scale.x = marker.scale.y = .003
                    marker.color.r,marker.color.g,marker.color.b = .10,.95,.85
                marker.color.a = 1.
                if len(xyz):
                    marker.points = [Point(x=x,y=y,z=z) for x,y,z in xyz]
                else:
                    marker.action = Marker.DELETE
                markers.append(marker)
        pub.publish(MarkerArray(markers=markers))

    table = json.loads((ROOT/'src/rebot_vr_mock/config/workcell.json').read_text())['table']
    table_size = table['depth_m'], table['width_m']
    kinematics = read_json(ROOT/'src/rebot_vr_mock/assets/qm100t/model.json')['kinematics']
    scene = ROOT/'.runtime/workcell-scene'
    report = OUT/'tracking-surfaces.json'
    bed_preview = OUT/'bed-preview.json'
    camera_report = OUT/'tracking-camera.json'

    def report_camera(last_frame_at=None, error=''):
        temp = camera_report.with_suffix('.tmp')
        temp.write_text(json.dumps(dict(last_frame_at=last_frame_at, error=error)))
        temp.replace(camera_report)

    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            report_camera()
            next_heartbeat = 0.
            while rclpy.ok() and enabled.is_file():
                started = False
                ctx = pipe = profile = None
                try:
                    # A lost DDS device can leave stale sensor discovery cached.
                    # Recreate discovery and the pipeline instead of retrying that device.
                    ctx = rs.context(settings)
                    pipe = rs.pipeline(ctx)
                    if not any(d.get_info(rs.camera_info.serial_number)==SERIAL for d in ctx.query_devices()):
                        report_camera(error='D555 device not discovered')
                        if discovery.failed(interface_index(D555_ADDRESS)):
                            node.get_logger().warning('Refreshing D555 discovery after network loss')
                            return True
                        time.sleep(.5)
                        continue
                    # Keep the original tracker cadence. The recorder sees the
                    # native stream independently of the 5 Hz scene updates.
                    tap = CameraTap('front')
                    frames = rs.frame_queue(1)
                    def deliver(frame, tap=tap, frames=frames):
                        if frame.is_frameset():
                            tap.observe(frame.as_frameset())
                            frames.enqueue(frame)
                    profile = pipe.start(config, deliver)
                    started = True
                    scale = profile.get_device().first_depth_sensor().get_depth_scale()
                    align = rs.align(rs.stream.color)
                    previous_frame = grid = pending = None
                    registration = Registration()
                    preview = PreviewPoints()
                    next_registration = next_bed = next_confirmation = next_report = 0
                    beds = BedHeights()
                    preview_heights = BedVisualSamples(PRINTERS)
                    preview_revision = None
                    for _ in range(20):
                        frames.wait_for_frame(1500)
                    while rclpy.ok() and enabled.is_file():
                        tick = time.monotonic()
                        fs = frames.wait_for_frame(1200).as_frameset()
                        color,depth = fs.get_color_frame(),fs.get_depth_frame()
                        if not color or not depth or color.frame_number == previous_frame:
                            continue
                        previous_frame = color.frame_number
                        if tick >= next_heartbeat:
                            report_camera(time.time())
                            discovery.frame()
                            next_heartbeat = tick + 1.
                        rgb = np.asanyarray(color.get_data())
                        if tick >= next_registration:
                            old_transform = registration.transform
                            try:
                                measured = np.asarray(table_transform(rs,profile,rgb,color,depth))
                            except (RuntimeError, ValueError) as exc:
                                measured = None
                                node.get_logger().warning(f'D555 table registration: {exc}', throttle_duration_sec=5.)
                            registration.observe(measured)
                            if registration.transform is not old_transform:
                                beds = BedHeights()
                                preview_heights = BedVisualSamples(PRINTERS)
                                preview = PreviewPoints()
                            delay = 15 if registration.ready else (1 if measured is None else .25)
                            next_registration = time.monotonic() + delay
                        if not registration.ready:
                            # Let the last preview expire by its short RViz lifetime
                            # if registration stays unavailable. A confirmation fit
                            # must not erase a valid preview for a single cycle.
                            report.unlink(missing_ok=True)
                            bed_preview.unlink(missing_ok=True)
                            time.sleep(max(0,.2-(time.monotonic()-tick)))
                            continue
                        transform = registration.transform
                        if grid is None:
                            grid = CameraGrid(color.profile.as_video_stream_profile().get_intrinsics())
                        aligned = align.process(fs).get_depth_frame()
                        d = np.asanyarray(aligned.get_data())
                        # A single synchronized exposure for a waiting MTC plan.
                        # The tracker remains the sole owner of the D555 stream.
                        request = OUT/'overhead-frame.request'
                        if request.exists():
                            token = request.read_text().strip()
                            if len(token) == 32 and all(c in '0123456789abcdef' for c in token):
                                path = OUT/f'overhead-{token}.npz'
                                if not path.exists():
                                    tmp = path.with_suffix('.tmp')
                                    with tmp.open('wb') as frame:
                                        np.savez(frame, color=rgb, xyz=(grid.rays * (d[...,None]*scale)).astype('f4'),
                                                 mask=d>0, world_camera=transform, timestamp=time.time(), serial=SERIAL)
                                    tmp.replace(path)
                        layout,live = read_json(scene/'layout.json'),read_json(scene/'live.json')
                        revision = layout.get('revision')
                        capture_revision = (revision, layout.get('bed_revision',0))
                        beds.reset(capture_revision)
                        if preview_revision != revision:
                            preview_heights = BedVisualSamples(PRINTERS)
                            preview_revision = revision
                        if pending is not None and pending.done():
                            observations = pending.result()
                            if sample_revision == revision and sample_transform is transform:
                                heights = preview_heights.update(observations)
                                temp = bed_preview.with_suffix('.tmp')
                                temp.write_text(json.dumps(dict(timestamp=time.time(), layout_revision=revision,
                                                               bed_down_mm=heights), allow_nan=False))
                                temp.replace(bed_preview)
                                if tick >= next_confirmation:
                                    expected = {entity['id']:entity.get('state',{}).get('bed_down_mm')
                                                for entity in layout.get('entities',[]) }
                                    beds.observe(observations,expected)
                                    next_confirmation = tick + 1
                            pending = None
                        if tick >= next_bed and pending is None:
                            poses = bed_entities(layout)
                            if poses:
                                sample_revision = revision
                                sample_transform = transform
                                pending = pool.submit(grid.measure_beds,rgb.copy(),d.copy(),scale,transform,poses)
                            next_bed = tick + .25
                        now = time.time()
                        surfaces = search_surfaces(layout,live,beds.down,table_size,now,beds.pending)
                        status = read_json(OUT/'status.json')
                        tracking = status.get('specimen_tracking') or {}
                        epoch = tracking.get('epoch')
                        clouds = {}
                        if (tracking.get('state','searching') == 'searching' and not status.get('busy')
                                and not status.get('cloud_attached') and 0<=now-status.get('timestamp',0)<3):
                            frame = grid.red_points(rgb,d,scale,transform)
                            clouds = {name:frame.specimen(surface) for name,surface in surfaces.items()}
                        outlines = display_surfaces(surfaces,layout,kinematics)
                        changed = preview.epoch != epoch
                        emit(outlines,preview.update(clouds,epoch=epoch))
                        if changed or tick >= next_report:
                            details = {}
                            for name,surface in outlines.items():
                                xyz = clouds.get(name, [])
                                details[name] = dict(searchable=name in surfaces,center_m=surface.pose[:3,3].tolist(),size_m=surface.size,
                                                     ceiling_m=surface.ceiling,points=len(xyz),
                                                     target_center_m=np.median(xyz,axis=0).tolist() if len(xyz) else None)
                            accepted = beds.fresh()
                            data = dict(timestamp=now, layout_revision=revision, bed_revision=capture_revision[1], observed_bed_down_mm=accepted,
                                        unconfirmed_beds=sorted(beds.pending),
                                        registration_updates=registration.updates,
                                        last_registration_shift_mm=registration.shift_mm,
                                        frame='world', surfaces=details, specimen_epoch=epoch)
                            tmp = report.with_suffix('.tmp')
                            tmp.write_text(json.dumps(data,allow_nan=False))
                            tmp.replace(report)
                            # Preview observations stay available to RViz and the
                            # explicit bed-refresh API. They must not silently
                            # replace the saved planning/collision reference.
                            next_report = tick+1
                        time.sleep(max(0,.2-(time.monotonic()-tick)))
                except (RuntimeError,ValueError,OSError) as exc:
                    emit({},{})
                    report.unlink(missing_ok=True)
                    bed_preview.unlink(missing_ok=True)
                    report_camera(error=str(exc))
                    node.get_logger().warning(str(exc))
                    if discovery.failed(interface_index(D555_ADDRESS)):
                        node.get_logger().warning('Refreshing stale D555 SDK stream')
                        return True
                    time.sleep(2)
                finally:
                    if started:
                        tap.close()
                        try:
                            pipe.stop()
                        except RuntimeError as exc:
                            node.get_logger().warning(f'D555 stream cleanup: {exc}')
                    profile = pipe = ctx = None
    finally:
        report.unlink(missing_ok=True)
        bed_preview.unlink(missing_ok=True)
        camera_report.unlink(missing_ok=True)
        if rclpy.ok():
            emit({},{})
            node.destroy_node()
            rclpy.shutdown()

if __name__=='__main__':
    try:
        if track():
            refresh_discovery(OUT/'tracking.enabled')
    except KeyboardInterrupt:pass
