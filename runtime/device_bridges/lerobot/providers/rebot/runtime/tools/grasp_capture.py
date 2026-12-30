#!/usr/bin/env python3
"""Read-only RGB-D snapshots with measured robot poses."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import json
import socket
import sys
import time
from pathlib import Path
import sys as _path_sys
_path_sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rebot_paths import resolve_paths
_rebot_paths = resolve_paths()
import xml.etree.ElementTree as E

import numpy as np
import pyrealsense2 as rs
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'src/rebot_vr_mock'))
from rebot_vr_mock.model import build_model
from rebot_vr_mock.grasp_geometry import CAMERA_SERIALS, fk
from rebot_vr_mock.hardware_observation import positions_to_joints
from rebot_vr_mock.skill_camera import CameraTap


def state(path):
    s = json.loads(path.read_text())
    if not 0 <= time.time()-s['timestamp'] < 1 or s.get('feedback_errors'):
        raise RuntimeError('No fresh robot feedback; capture aborted')
    if s.get('side_schema') != 'operator_left_right_v2' or set(s['raw']) != {'left','right'}:
        raise RuntimeError('Unknown side mapping / incomplete feedback')
    joints = {}
    for side, q in s['raw'].items():
        names, values = positions_to_joints(side,q)
        joints.update(zip(names,values))
    return s,joints


def next_rgbd(wait, requested_at, deadline):
    """Read USB frames that arrived after this request, with no cached fallback."""
    arrival = rs.frame_metadata_value.time_of_arrival
    while time.monotonic() < deadline:
        frames = wait(500)
        color, depth = frames.get_color_frame(), frames.get_depth_frame()
        if all(frame and frame.supports_frame_metadata(arrival)
               and requested_at <= frame.get_frame_metadata(arrival) / 1000.
               for frame in (color, depth)):
            return frames
    raise RuntimeError('No new synchronized D405 color and depth frames after capture request')


class WristStream:
    def __init__(self, context, side, health=None):
        self.side = side
        self.health = health
        self.last_report = 0.
        self.warmed = False
        self.evidence = None
        self.record_until = self.last_frame_saved = 0.
        self.writer = self.pending = None
        self.frames = rs.frame_queue(1)
        self.skill_tap = CameraTap(side + '_wrist')
        self.align = rs.align(rs.stream.color)
        self.cloud = rs.pointcloud()
        self.pipeline = rs.pipeline(context)
        config = rs.config()
        config.enable_device(CAMERA_SERIALS[side])
        config.enable_stream(rs.stream.depth,640,480,rs.format.z16,30)
        config.enable_stream(rs.stream.color,640,480,rs.format.rgb8,30)
        profile = self.pipeline.start(config, self.on_frame)
        try:
            self.scale = profile.get_device().first_depth_sensor().get_depth_scale()
        except BaseException:
            self.close()
            raise

    def warm(self):
        for _ in range(30):
            self.wait_frame(2000)
        self.warmed = True

    def on_frame(self, frame):
        if not frame.is_frameset():
            return
        synced = frame.as_frameset()
        if not synced.get_color_frame() or not synced.get_depth_frame():
            return
        if self.evidence is not None:
            self.evidence.observe(synced)
        now = time.time()
        # An optional short evidence clip shares the resident stream. Never
        # let JPEG encoding queue up or hold a RealSense frame for disk I/O.
        if (now < self.record_until and now-self.last_frame_saved >= .045
                and (self.pending is None or self.pending.done())):
            try:
                if self.writer is None:
                    self.writer = ThreadPoolExecutor(max_workers=1)
                rgb = np.asanyarray(synced.get_color_frame().get_data()).copy()
                dest = self.health.with_suffix('.clip') / f'{now}.jpg'
                self.pending = self.writer.submit(Image.fromarray(rgb).save, dest, quality=94)
                self.last_frame_saved = now
            except (RuntimeError, ValueError, OSError):
                self.record_until = 0.
        self.skill_tap.observe(synced)
        self.frames.enqueue(frame)
        if self.health is not None and self.warmed and now - self.last_report >= .5:
            self.last_report = now
            try:
                temp = self.health.with_suffix('.tmp')
                status = {'timestamp': now}
                if self.evidence is not None:
                    result, readings = self.evidence.snapshot
                    if readings and 0 <= now-readings['frames'][-1][0] < 1.:
                        status['turn_window'] = readings
                    if result and 0 <= now-result['frame_time'] < 1.:
                        status['aperture'] = result
                temp.write_text(json.dumps(status))
                temp.replace(self.health)
                clip = self.health.with_suffix('.clip')
                if clip.is_dir():
                    self.record_until = (clip/'record').stat().st_mtime + 45.
            except OSError:
                pass

    def watch_opening(self, model):
        from wrist_feedback import WristEvidence
        from grasp_overhead import measure_open_jaw
        fixed = fk(model, {})
        tcp_camera = (np.linalg.inv(fixed[self.side+'_tcp']) @
                      fixed[self.side+'_camera_color_optical_frame'])
        align = rs.align(rs.stream.color)
        cloud = rs.pointcloud()

        def measure(frames):
            arrival = rs.frame_metadata_value.time_of_arrival
            depth, color = frames.get_depth_frame(), frames.get_color_frame()
            stamp = min(f.get_frame_metadata(arrival) for f in (depth, color)) / 1000.
            aligned = align.process(frames)
            points = cloud.calculate(aligned.get_depth_frame())
            xyz = np.asanyarray(points.get_vertices()).view(np.float32).reshape(480,640,3)
            rgb = np.asanyarray(aligned.get_color_frame().get_data())
            mask = (xyz[:,:,2] >= .07) & (xyz[:,:,2] <= .5) & np.isfinite(xyz).all(axis=2)
            lo, hi, _ = measure_open_jaw(xyz, rgb, mask, tcp_camera)
            return stamp, (hi-lo)*1000.

        self.evidence = WristEvidence(self.side, _rebot_paths.state_root/'hardware-sink-status.json',
                                      measure)

    def wait_frame(self, timeout):
        return self.frames.wait_for_frame(timeout).as_frameset()

    def close(self):
        if self.evidence is not None:
            self.evidence.close()
        self.pipeline.stop()
        self.skill_tap.close()
        if self.writer is not None:
            self.writer.shutdown(wait=False)

    def capture(self, status_path, output, model):
        requested = time.time()
        _, q0 = state(status_path)
        frames = next_rgbd(self.wait_frame, requested, time.monotonic()+2)
        received = time.time()
        aligned = self.align.process(frames)
        depth = aligned.get_depth_frame()
        points = self.cloud.calculate(depth)
        xyz = np.asanyarray(points.get_vertices()).view(np.float32).reshape(480,640,3).copy()
        rgb = np.asanyarray(aligned.get_color_frame().get_data()).copy()
        mask = (xyz[:,:,2] >= .07) & (xyz[:,:,2] <= .5) & np.isfinite(xyz).all(axis=2)

        deadline = time.monotonic()+1
        while True:
            after, q1 = state(status_path)
            if max(abs(q1[k]-q0[k]) for k in q0) > .005:
                raise RuntimeError('Arm moved during snapshot; hold still and recapture')
            if after['timestamp'] >= received:
                break
            if time.monotonic() >= deadline:
                raise RuntimeError('No robot feedback after D405 frame arrival')
            time.sleep(.02)

        frame = self.side+'_camera_color_optical_frame'
        transform = fk(model,q1)[frame]
        intr = depth.profile.as_video_stream_profile().intrinsics
        meta = {'serial':CAMERA_SERIALS[self.side],'side':self.side,'frame':frame,
                'time':time.time(),'frame_received_time':received,'joints':q1,
                'world_camera':transform.tolist(), 'calibrated':False,
                'extrinsics_source':'Seeed nominal D405 mount CAD',
                'hardware_fault':after.get('fault'),'feedback_time':after['timestamp'],
                'depth_scale_m':self.scale,
                'intrinsics':[intr.fx,intr.fy,intr.ppx,intr.ppy], 'valid_points':int(mask.sum())}
        output.mkdir(parents=True,exist_ok=True)
        np.savez(output/'rgbd.npz',xyz=xyz,color=rgb,mask=mask)
        Image.fromarray(rgb).save(output/'color.png', compress_level=1)
        (output/'metadata.json').write_text(json.dumps(meta,indent=2))
        print(json.dumps({'side':self.side,'points':int(mask.sum()),'output':str(output)}))


def camera_handlers(sides, lifetime, health=None):
    # These two serials are physical USB devices. Skip network camera discovery.
    context = rs.context({'dds': {'enabled': False}})
    streams, errors = {}, {}
    for side in sides:
        try:
            try:
                stream = WristStream(context, side, health)
            except RuntimeError as exc:
                if 'failed to set power state' not in str(exc).lower():
                    raise
                # The two wrist devices can be powered up concurrently.
                # Retry the affected serial once, staggered across USB ports.
                time.sleep(.45 if side == 'left' else .85)
                stream = WristStream(context, side, health)
            streams[side] = stream
            lifetime.callback(stream.close)
        except RuntimeError as exc:
            errors[side] = str(exc)
    if streams:
        with ThreadPoolExecutor(max_workers=len(streams)) as pool:
            warming = {side:pool.submit(stream.warm) for side,stream in streams.items()}
            for side, future in warming.items():
                try:
                    future.result()
                except RuntimeError as exc:
                    errors[side] = str(exc)
    if sides[0] in errors:
        raise RuntimeError(f'D405 {sides[0]} unavailable: {errors[sides[0]]}')
    model = E.fromstring(build_model(ROOT/'src/rebot_vr_mock/vendor')[0])

    if health is not None and len(streams) == 1:
        try:
            streams[sides[0]].watch_opening(model)
        except Exception as exc:
            print(f'Wrist diagnostic unavailable: {exc}', file=sys.stderr)

    def capture(argv):
        args = snapshot_args(argv)
        if args.side not in streams or args.side in errors:
            raise RuntimeError(f'D405 {args.side} unavailable: {errors.get(args.side, "not prewarmed")}')
        streams[args.side].capture(args.status_file,args.output,model)
    return {'grasp_capture.py':capture}


def snapshot_args(argv):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--side',choices=['left','right'],required=True)
    p.add_argument('--status-file',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    return p.parse_args(argv)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    with ExitStack() as lifetime:
        if '--fd' in argv:
            from grasp_model_worker import serve
            parser = argparse.ArgumentParser(description=__doc__)
            parser.add_argument('--fd',type=int,required=True)
            parser.add_argument('--warm',nargs='+',choices=['left','right'],required=True)
            parser.add_argument('--health-file',type=Path)
            args = parser.parse_args(argv)
            with socket.socket(fileno=args.fd) as conn:
                return serve(conn,lambda:camera_handlers(tuple(dict.fromkeys(args.warm)),lifetime,args.health_file))
        args = snapshot_args(argv)
        camera_handlers((args.side,),lifetime)['grasp_capture.py'](argv)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
