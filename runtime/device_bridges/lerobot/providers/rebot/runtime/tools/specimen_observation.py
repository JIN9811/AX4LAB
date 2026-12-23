"""Read fresh wrist RGB-D in place. The observer never commands a recovery motion."""
import json
import time
import uuid
from pathlib import Path

import numpy as np
from rebot_vr_mock.gripper_width import open_position

from rebot_vr_mock.grasp_geometry import CAMERA_SERIALS, fk
from rebot_vr_mock.grasp_search import Region, detect_specimen
from rebot_vr_mock.table_registration import register_capture
from rebot_vr_mock.specimen_verification import (
    VerificationStopped, cad_measurement, classify, surface_measurement,
)
from scan_motion import capture_command

ROOT = Path(__file__).resolve().parents[1]


def verification_region(node,xy,support_z):
    """Pick observations stay referenced to their selected physical support."""
    selected=getattr(node,'region',None)
    if isinstance(selected,Region) and selected.surface is not None:
        if support_z is None or (abs(selected.z-support_z)<1e-6 and selected.contains_xy(xy)):
            return selected
    if support_z is not None:
        # A placed specimen can be on a different support from its pickup region.
        if hasattr(node, 'read_search_surface'):
            try:
                support, _ = node.read_search_surface('utm_platen')
            except (RuntimeError, ValueError):
                support = None
            if support and abs(support.z-support_z)<1e-6 and support.contains_xy(xy):
                return support
        pan=(getattr(node,'scale_status',None) or {}).get('pan_surface_estimated')
        if np.shape(pan)==(3,) and np.isfinite(pan).all() and abs(pan[2]-support_z)<1e-6:
            region=Region(x=pan[0],y=pan[1],z=pan[2],size=.130,surface='scale_pan',circle=True)
            if region.contains_xy(xy):
                return region
    # Legacy point placement specifies its local XY/Z, without a named footprint.
    # Keep the historic table neighbourhood for Z=0. For a raised placement,
    # use a local patch around the specified point on that support.
    height=0. if support_z is None else support_z
    size=.3 if height==0. else .13
    xy=np.clip(xy,[size/2,-.45+size/2],[.9-size/2,.45-size/2])
    return Region(x=float(xy[0]),y=float(xy[1]),z=height,size=size)


def capture_frame(node, side, folder, *, support_xy=None,support_z=None):
    started = time.time()
    node.subprocess(capture_command(ROOT, node.a.runtime/'venv/bin/python', side, node.a.status, folder), 25)
    meta = json.loads((folder/'metadata.json').read_text())
    if (meta['side'] != side or meta['serial'] != CAMERA_SERIALS[side]
            or not started <= meta['feedback_time'] <= meta['time'] <= time.time()
            or not 0 <= meta['time'] - meta['feedback_time'] <= 1 or meta.get('hardware_fault')):
        raise ValueError('Capture lacks fresh synchronized feedback for this camera')
    if support_xy is not None:
        region=verification_region(node,support_xy,support_z)
        with np.load(folder/'rgbd.npz') as frame:
            meta = register_capture(frame['xyz'], frame['color'], frame['mask'], meta, region)
    (folder/'registered-metadata.json').write_text(json.dumps(meta, indent=2))
    return meta


def run_detector(node, folder, prior, *, unique):
    prior_file = folder/'prior.json'
    prior_file.write_text(json.dumps(prior.tolist()))
    output = folder/'yolo'
    args = [str(node.a.yolo_runtime/'venv/bin/python'), str(ROOT/'tools/held_object_detect.py'),
            '--capture', str(folder), '--output', str(output), '--upstream', str(node.a.yolo_upstream),
            '--config', str(node.a.yolo_config), '--prior', str(prior_file)]
    node.subprocess(args + (['--unique'] if unique else []), 45)
    return output


def fit_cad(node, folder, detector):
    region = folder/'region.json'
    region.write_text(json.dumps({'region': node.region.dump()}))
    output = folder/'foundationpose'
    # --held disables tabletop projection for both stages. Projecting a dropped
    # or floating specimen onto the support would invalidate verification.
    node.subprocess([str(node.a.foundation_runtime/'venv/bin/python'), str(ROOT/'tools/foundationpose_infer.py'),
                     '--capture', str(folder), '--mask', str(detector/'target-mask.npy'), '--output', str(output),
                     '--upstream', str(node.a.foundation_runtime/'FoundationPose'), '--config', str(node.a.foundation_config),
                     '--region', str(region), '--held'], 45)
    return json.loads((output/'result.json').read_text())


class NearbySpecimen:
    def __init__(self, center):
        self.center = center

    def contains(self, world):
        return np.linalg.norm(world - self.center, axis=-1) < .08


def measure(node, camera, folder, expected, dimensions, cad, support_z=None):
    meta = capture_frame(node, camera, folder, support_xy=expected[:2, 3], support_z=support_z)
    yolo = cad or node.a.grasp_backend in ('yolo_obb','yolo_foundationpose')
    if yolo:
        detector = run_detector(node, folder, expected, unique=True)
        if cad:
            result = fit_cad(node, folder, detector)
            if Path(result['capture']) != folder.resolve():
                raise ValueError('Pose belongs to another capture')
            return cad_measurement(result), meta
        mask = np.load(detector/'target-mask.npy')
    with np.load(folder/'rgbd.npz') as frame:
        xyz = frame['xyz']
        camera_pose = np.asarray(meta['world_camera'])
        if not yolo and support_z is None and getattr(node, 'direct_platen_pick', False) is True:
            # Check measured motion without assuming red material or cropping
            # the observation to the desired object's exact dimensions.
            world = xyz @ camera_pose[:3, :3].T + camera_pose[:3, 3]
            mask = node.region.contains(world) & NearbySpecimen(expected[:3, 3]).contains(world)
        elif not yolo:
            mask = detect_specimen(frame['color'], xyz, camera_pose, NearbySpecimen(expected[:3, 3]),
                                   require_unique=True)['mask']
        points = xyz[mask & frame['mask']] @ camera_pose[:3, :3].T + camera_pose[:3, 3]
    return surface_measurement(points, expected, dimensions), meta


def verify(node, stage, side, expected, dimensions, *, tcp_before, cad, start_z=None,
           support_z=None, level=False, face=None, open_min=None):
    full_open_min=open_position(side)-np.deg2rad(5)
    if open_min is None:open_min=full_open_min
    node.phase = 'PLACE_VERIFY' if stage == 'place' else 'PICK_VERIFY'
    node.detail = {'pick':'Observing the specimen after lift', 'before_lift':'Observing the specimen before resume',
                   'place':'Observing the specimen after retreat'}[stage]
    node.verification = None
    node.publish()
    for attempt, camera in enumerate((side, 'left' if side == 'right' else 'right'), 1):
        folder = node.run_dir / ('verify-' + stage + '-' + uuid.uuid4().hex[:8])
        try:
            node.pick_check()
            _, before = node.state(True)
            try:
                sample, meta = measure(node, camera, folder, expected, dimensions, cad, support_z)
                verdict = classify(stage, sample, expected, start_z=start_z, support_z=support_z, level=level, face=face)
            except (ValueError, KeyError, RuntimeError, OSError, TypeError) as exc:
                meta = None
                verdict = dict(outcome='insufficient', reason=str(exc))
            node.pick_check()
            status, now = node.state(True)
            if meta is not None:
                joints = [k for k in now if '_gripper_' not in k]
                if (not joints or any(not np.isfinite([before[k], meta['joints'][k], now[k]]).all()
                        or np.ptp([before[k], meta['joints'][k], now[k]]) > .01 for k in joints)):
                    verdict = dict(outcome='insufficient', reason='Arms moved during observation')
            raw = float(status['raw'][side][6])
            tcp = fk(node.model, now)[side+'_tcp']
            travel = float(tcp[2, 3] - tcp_before[2, 3])
            if not np.isfinite(raw) or not np.isfinite(travel):
                verdict = dict(outcome='insufficient', reason='Nonfinite gripper or TCP feedback')
            elif stage in ('pick','before_lift') and (raw <= .15 or raw >= full_open_min):
                verdict = dict(outcome='failure', reason='Gripper empty or open after lift')
            elif stage == 'place' and raw < open_min:
                verdict = dict(outcome='failure', reason='Gripper opening lost after release')
            elif stage != 'before_lift' and travel < .035:
                verdict = dict(outcome='insufficient', reason='Measured lift or retreat below 35 mm')
            verdict.update(tcp_rise_m=travel if np.isfinite(travel) else None)
        except (RuntimeError, OSError, ValueError, KeyError, TypeError) as exc:
            # Owner faults and cancellation must never trigger a second capture.
            verdict = dict(outcome='insufficient', reason=str(exc))
            attempt_again = False
        else:
            attempt_again = verdict['outcome'] == 'insufficient' and attempt == 1
        action = 'continue' if verdict['outcome'] == 'success' else 'reobserve' if attempt_again else 'stop'
        node.verification = dict(schema='rebot.specimen_verification.v1', run_id=node.run_dir.name, stage=stage, side=side, camera=camera, attempt=attempt, action=action,
                                 source=str(folder), **verdict)
        node.log('SPECIMEN_VERIFICATION', **node.verification)
        node.publish()
        if action == 'continue':
            return sample
        if action == 'stop':
            raise VerificationStopped(f"{stage} {verdict['outcome']}: {verdict['reason']}")
