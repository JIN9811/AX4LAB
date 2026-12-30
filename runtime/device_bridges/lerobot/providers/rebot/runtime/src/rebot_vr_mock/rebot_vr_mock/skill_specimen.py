"""Save the first wrist observation of a specimen in AX4LAB world coordinates."""
from datetime import datetime
import json
import math
from pathlib import Path

import numpy as np
from scipy.spatial.transform import Rotation

from .grasp_geometry import CAMERA_SERIALS


def _captures(folder, start, end):
    for path in folder.glob('*/metadata.json'):
        try:
            meta = json.loads(path.read_text())
            if start <= meta['time'] <= end:
                yield meta
        except (OSError, ValueError, KeyError, TypeError):
            continue


def _boxes(log, start, end):
    for line in log:
        if 'SPECIMEN_COLLISION' not in line:
            continue
        try:
            event = json.loads(line)
            if event['event'] != 'SPECIMEN_COLLISION' or not start <= event['timestamp'] <= end:
                continue
            matrix = np.asarray(event['world_box'], dtype=float)
            if matrix.shape != (4, 4) or not np.isfinite(matrix).all():
                continue
            rotation = matrix[:3, :3]
            quat = Rotation.from_matrix(rotation).as_quat().tolist()
            dims = event.get('dimensions_m')
            if dims is not None and not np.isfinite(np.asarray(dims, dtype=float)).all():
                dims = None
            yield event['timestamp'], dict(
                schema='specimen_pose.v1', source='d405_pick_box', frame='world', estimated=True,
                dimensions_m=dims, world_transform=matrix.tolist(),
                position_isaac_world_mm={k: float(x)*1000 for k, x in zip('xyz', matrix[:3, 3])},
                orientation_xyzw=quat,
                orientation_deg={'yaw': math.degrees(math.atan2(rotation[1, 0], rotation[0, 0]))})
        except (ValueError, KeyError, TypeError, OverflowError):
            continue


def initial_specimen(root, markers, run):
    """Reuse the first fitted D405 box in this run, even if the clip starts later."""
    if root is None:
        return None
    start = datetime.fromisoformat(run['started_at']).timestamp()
    end = datetime.fromisoformat(run['finished_at']).timestamp() if run.get('finished_at') else math.inf
    # Only read folders named by this recording's phase markers. Never use a global latest pose.
    names = (m['folder'] for m in markers if isinstance(m.get('folder'), str))
    for name in dict.fromkeys(names):
        if not name or Path(name).name != name or name == '..':
            continue
        folder = root/name
        captures = list(_captures(folder, start, end))
        if not captures:
            continue
        try:
            with (folder/'events.jsonl').open() as log:
                for timestamp, pose in _boxes(log, start, end):
                    # Identify the exposure before checking its serial so an overhead
                    # box cannot inherit an older wrist observation in the same run.
                    camera = max((c for c in captures if c['time'] <= timestamp),
                                 key=lambda c: c['time'], default=None)
                    if camera is None or camera.get('side') not in CAMERA_SERIALS:
                        continue
                    if camera.get('serial') != CAMERA_SERIALS[camera['side']]:
                        continue
                    pose.update(camera_serial=camera['serial'], arm=camera['side'], observed_at=camera['time'])
                    return dict(ok=True, source=pose['source'], pose=pose)
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return None
