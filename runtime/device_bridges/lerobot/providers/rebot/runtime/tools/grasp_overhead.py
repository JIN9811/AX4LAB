"""Request one registered table exposure from the running D555 tracker."""
import json
from queue import Empty, Queue
import threading
import time
import uuid
from pathlib import Path

import numpy as np
from scipy.ndimage import label

from rebot_vr_mock.grasp_geometry import grasp_targets


class TransferCamera:
    """Record front-camera frames during the existing transfer motion."""
    def __init__(self, folder, log):
        self.folder = folder
        self.log = log
        self.frames = Queue()
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.record, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def mark(self, stage):
        self.frames.put_nowait(stage)

    def record(self):
        import cv2
        device = '/dev/v4l/by-id/usb-046d_Logitech_BRIO_1CD057A6-video-index0'
        camera = cv2.VideoCapture(device, cv2.CAP_V4L2)
        try:
            if not camera.isOpened():
                self.log('TRANSFER_FRONT_CAMERA_UNAVAILABLE', device=device)
                return
            camera.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*'MJPG'))
            camera.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
            camera.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
            camera.set(cv2.CAP_PROP_FPS, 15.)
            while not self.stop.is_set():
                ok, frame = camera.read()
                if not ok:
                    self.stop.wait(.025)
                    continue
                try:
                    stage = self.frames.get_nowait()
                except Empty:
                    continue
                cv2.imwrite(str(self.folder/f'front-{stage.lower()}.jpg'), frame)
        finally:
            camera.release()

    def __exit__(self, *_):
        self.stop.set()
        self.thread.join(1.)


def check_stationary(before, after):
    # Same fixed optical frame; tabletop fit jitter is irrelevant to this check.
    centers = [np.asarray(meta.get("optical_center"), dtype=float) for meta in (before, after)]
    if any(c.shape != (3,) or not np.isfinite(c).all() for c in centers):
        raise RuntimeError("Missing fixed-camera specimen position")
    delta = centers[1] - centers[0]
    if np.linalg.norm(delta[:2]) > .008 or abs(delta[2]) > .012:
        raise RuntimeError("Specimen moved since the wrist scan; capture again")


class D555ExposureUnavailable(RuntimeError):
    pass


def request_d555_frame(node):
    root = node.a.output
    token = uuid.uuid4().hex
    request = root / "overhead-frame.request"
    path = root / f"overhead-{token}.npz"
    started = time.time()
    tmp = request.with_suffix(".tmp")
    tmp.write_text(token)
    tmp.replace(request)
    try:
        deadline = time.monotonic() + 7
        while not path.is_file():
            if node.stop_event.wait(.05):
                raise RuntimeError("Capture canceled")
            if time.monotonic() >= deadline:
                raise D555ExposureUnavailable("No fresh D555 exposure from the table tracker")
        with np.load(path) as data:
            stamp = float(data["timestamp"])
            if str(data["serial"]) != "262522301213" or not started <= stamp <= time.time():
                raise RuntimeError("Unexpected D555 exposure")
            rgb, xyz, valid, tf = (data[k] for k in ("color", "xyz", "mask", "world_camera"))
    finally:
        if request.exists() and request.read_text().strip() == token:
            request.unlink(missing_ok=True)
        path.unlink(missing_ok=True)
    return stamp, rgb, xyz, valid, tf


def capture_table(node, joints, *, infer=True, check_only=False):
    import cv2
    controls = getattr(node, 'camera_controls', None)
    repaired = False
    if controls is not None:
        if not controls.d555_enabled():
            raise RuntimeError('D555 is disabled')
        repaired = controls.recover_d555()
    try:
        stamp, rgb, xyz, valid, tf = request_d555_frame(node)
    except D555ExposureUnavailable:
        if controls is None or repaired or node.stop_event.is_set() or not controls.recover_d555(force=True):
            raise
        stamp, rgb, xyz, valid, tf = request_d555_frame(node)
    world = xyz @ tf[:3,:3].T + tf[:3,3]
    hsv = cv2.cvtColor(rgb,cv2.COLOR_RGB2HSV)
    red = ((hsv[...,0]<=8)|(hsv[...,0]>=170)) & (hsv[...,1]>=95) & (hsv[...,2]>60)
    # Identify objects in RGB first: holes in aligned depth can split a single
    # gyroid into several disconnected patches. Keep measured depth samples only.
    labels,_ = label(red, structure=np.ones((3,3)))
    inside = valid & node.region.contains(world)
    ids = np.flatnonzero(np.bincount(labels[inside])[1:] >= 45) + 1
    if len(ids) != 1:
        raise RuntimeError(f"Expected one tabletop specimen, detected {len(ids)}")
    target = (labels == ids[0]) & inside
    meta = dict(frame="d555_color_optical_frame", time=stamp, world_camera=tf.tolist(),
                joints=joints, calibrated=False, optical_center=np.median(xyz[target],axis=0).tolist(), world_center=np.median(world[target],axis=0).tolist())
    if check_only:
        return meta
    folder = node.run_dir / "overhead"
    folder.mkdir()
    (folder/"metadata.json").write_text(json.dumps(meta))
    np.savez_compressed(folder/"rgbd.npz", color=rgb, xyz=xyz, mask=valid)
    np.save(folder/"target-mask.npy",target)
    node.fused = world[valid], rgb[valid], target[valid]
    with node.publish_lock:
        node.scene_points = world[target].tolist()
        node.scene_colors = (rgb[target]/255.).tolist()
        node.scene_target = [True]*int(target.sum())
    if not infer:
        return meta
    tool = node.a.runtime/"venv/bin/python"
    script = Path(__file__).with_name("graspnet_infer.py").resolve()
    options = ["--yaw-samples", "12"]
    if node.region.surface in (None, "table"):
        # Keep tilted optical views and their distinct orientations for the
        # same parallel-jaw selection used on the wrist GraspNet path.
        options.append("--sample-tilts")
    node.subprocess([str(tool),str(script),"--runtime",str(node.a.runtime),"--capture",str(folder),
                     "--target-mask",str(folder/"target-mask.npy"), *options],90)
    node.candidates = []
    for row in np.load(folder/"grasps.npy"):
        goal, pre = grasp_targets(row,tf,.08)
        if node.region.contains(goal[:3,3]) and node.region.approach_clear(goal,pre):
            node.candidates.append((row,goal,pre,joints))
    return meta


def wrist_target_mask(node, folder, frame, transform, *, yolo=False, unique=False):
    from rebot_vr_mock.grasp_search import detect_specimen
    if yolo:
        from specimen_observation import run_detector
        detected = run_detector(node, folder, node.specimen_world, unique=unique)
        return np.load(detected/'target-mask.npy') & frame['mask']
    return detect_specimen(frame['color'], frame['xyz'], transform, node.region,
                           require_unique=unique)['mask'] & frame['mask']


def verify_wrist_target(node, *, yolo=False, xy_tolerance=.008):
    from specimen_observation import capture_frame
    box = node.specimen_world
    folder = node.run_dir/"pregrasp-wrist"
    meta = capture_frame(node,node.side,folder,support_xy=box[:2,3],support_z=node.region.z)
    tf = np.asarray(meta["world_camera"])
    with np.load(folder/"rgbd.npz") as frame:
        mask = wrist_target_mask(node, folder, frame, tf, yolo=yolo, unique=True)
        if not mask.any():
            raise RuntimeError("No unique specimen at pregrasp")
        cloud = frame["xyz"][mask] @ tf[:3,:3].T + tf[:3,3]
    local = (cloud-box[:3,3]) @ box[:3,:3]
    low,high = np.quantile(local,[.025,.975],axis=0)
    extent = np.asarray(node.pick_object.primitives[0].dimensions)
    if np.any(high[:2]-low[:2] < .45*extent[:2]) or np.any(np.abs(.5*(high[:2]+low[:2])) > xy_tolerance):
        raise RuntimeError("Wrist point cloud no longer centers on the planned specimen")
    tolerance = np.array([xy_tolerance, xy_tolerance, .008])
    if np.any(low < -.5*extent-tolerance) or np.any(high > .5*extent+tolerance):
        raise RuntimeError("Wrist point cloud extends outside the planned specimen bounds")
    node.log("WRIST_TARGET_VERIFIED", points=len(local),center_delta_mm=((high+low)*500).tolist())


def open_jaw_aperture(folder, tcp_camera):
    """Measure the two dark finger tips in wrist RGB-D, in metres at the TCP."""
    with np.load(folder/"rgbd.npz") as frame:
        return measure_open_jaw(frame["xyz"], frame["color"], frame["mask"], tcp_camera)


def measure_open_jaw(points, color, valid, tcp_camera):
    """Identify the same two finger tips in an in-memory or saved frame."""
    xyz = points @ tcp_camera[:3, :3].T + tcp_camera[:3, 3]
    dark = color.max(axis=-1) < 105
    x, y, z = xyz.transpose(2, 0, 1)
    near_tip = valid & dark & (x > -.035) & (x < .015) & (np.abs(z) < .022)
    tips = []
    for sign in (-1, 1):
        labels, n = label(near_tip & (sign*y > .018) & (sign*y < .065), structure=np.ones((3, 3)))
        if not n:
            raise RuntimeError("Open finger tip not visible in wrist depth")
        counts = np.bincount(labels.ravel())
        component = 1 + np.argmax(counts[1:])
        pts = xyz[labels == component]
        if len(pts) < 80:
            raise RuntimeError("Too few wrist depth points on the open finger")
        front = pts[pts[:, 0] >= np.quantile(pts[:, 0], .80)]
        tips.append((sign * np.quantile(sign * front[:, 1], .025), np.median(front[:, 0])))
    low, high = tips[0][0], tips[1][0]
    if not .045 < high - low < .12 or abs(tips[0][1] - tips[1][1]) > .008:
        raise RuntimeError("Open finger tips cannot be resolved in wrist depth")
    return float(low), float(high), float(np.mean([t[1] for t in tips]))


def fits_open_jaws(box, dimensions, target, aperture):
    """Clip the scanned box to the swept half-space behind the leading fingertips."""
    from itertools import product
    corners = np.array(list(product((-.5, .5), repeat=3))) * dimensions
    world = corners @ box[:3, :3].T + box[:3, 3]
    local = (world - target[:3, 3]) @ target[:3, :3]
    low, high, tip_x = aperture
    if local[:, 0].min() > tip_x - .008:
        return False
    footprint = list(local[local[:, 0] <= tip_x, 1])
    for i, start in enumerate(local):
        for bit in (1, 2, 4):
            j = i ^ bit
            if i >= j:
                continue
            end = local[j]
            if (start[0] - tip_x) * (end[0] - tip_x) < 0:
                fraction = (tip_x - start[0]) / (end[0] - start[0])
                footprint.append(start[1] + fraction * (end[1] - start[1]))
    return min(footprint) >= low + .003 and max(footprint) <= high - .003


def check_between_fingers(node, aperture, *, yolo=False):
    from specimen_observation import capture_frame
    folder = node.run_dir / "before-close"
    meta = capture_frame(node, node.side, folder, support_xy=node.specimen_world[:2, 3], support_z=node.region.z)
    with np.load(folder / "rgbd.npz") as frame:
        # Pick the same specimen-sized region observed at pregrasp. Depth speckles
        # and an isolated small red mark cannot satisfy the physical width check.
        mask = wrist_target_mask(node, folder, frame, np.asarray(meta["world_camera"]), yolo=yolo)
        xyz = frame["xyz"][mask]
    if len(xyz) < 150:
        raise RuntimeError("No specimen-sized depth patch at the fingers")
    local = xyz @ node.tcp_camera[:3, :3].T + node.tcp_camera[:3, 3]
    low, high, tip_x = aperture
    # Only material already inside the insertion depth can be gripped.
    inserted = local[(local[:, 0] < tip_x - .002) & (local[:, 0] > tip_x - .045)]
    if len(inserted) < 100:
        raise RuntimeError("Specimen has not entered the open fingers")
    left, right = np.quantile(inserted[:, 1], [.025, .975])
    node.log("JAW_TARGET", points=len(inserted), target_y_mm=[left*1000, right*1000],
             inner_y_mm=[low*1000, high*1000])
    if left < low + .001 or right > high - .001 or not left < -.008 < .008 < right:
        raise RuntimeError("Specimen is outside the measured open finger gap")
