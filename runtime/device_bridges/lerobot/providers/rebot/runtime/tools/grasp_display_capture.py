"""Display a registered capture in the same world frame as its saved MTC plan."""
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np

from rebot_vr_mock.grasp_fusion import fuse_clouds


def save_display(node):
    path = node.a.output / 'visualization-cloud.npz'
    data = dict(xyz=node.scene_points, color=node.scene_colors, target=node.scene_target)
    if node.specimen_world is not None:
        data['object_world'] = node.specimen_world
    source = getattr(node, 'cloud_source', None)
    if source:
        data['source'] = json.dumps(source)
    with NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
        try:
            np.savez_compressed(temporary, **data)
            temporary.flush()
            os.replace(temporary.name, path)
        finally:
            Path(temporary.name).unlink(missing_ok=True)


def restore_display(node, recover_object=False):
    path = node.a.output / 'visualization-cloud.npz'
    if not path.is_file():
        return False
    with np.load(path) as data:
        source = json.loads(str(data['source'])) if 'source' in data else None
        if not source and not (recover_object and 'object_world' in data):
            return False
        node.scene_points = data['xyz'].tolist()
        node.scene_colors = data['color'].tolist()
        node.scene_target = data['target'].tolist()
        node.specimen_world = data['object_world'].copy() if 'object_world' in data else None
        node.cloud_source = source
    return True


def read_plan_cloud(folder):
    meta = json.loads((folder / 'metadata.json').read_text())
    plan = json.loads((folder / 'verified-plan.json').read_text())
    if not meta.get('capture_utc') or meta['capture_utc'] != plan.get('capture_utc'):
        raise ValueError('Plan and RGB-D capture times differ')
    transform = np.asarray(meta['world_camera'], dtype=float)
    if (transform.shape != (4, 4) or not np.isfinite(transform).all()
            or not np.allclose(transform[3], [0, 0, 0, 1])
            or not np.allclose(transform[:3,:3].T @ transform[:3,:3], np.eye(3), atol=1e-4)
            or not np.isclose(np.linalg.det(transform[:3,:3]), 1, atol=1e-4)):
        raise ValueError('Invalid capture-to-world transform')
    with np.load(folder / 'rgbd.npz') as data:
        valid = data['mask']
        target = np.load(folder / 'target-mask.npy')
        if valid.dtype != bool or target.dtype != bool or target.shape != valid.shape:
            raise ValueError('Invalid capture mask')
        xyz = data['xyz'][valid]
        rgb = data['color'][valid]
        target = target[valid]
    world = xyz @ transform[:3,:3].T + transform[:3,3]
    inside = np.all(np.abs(world[:,:2] - plan['roi_center_m']) <= plan['roi_size_m']/2, axis=1)
    inside &= (world[:,2] >= -.025) & (world[:,2] <= .15)
    points, colors, mask = fuse_clouds([dict(xyz=world[inside], color=rgb[inside],
                                             target=target[inside], world_camera=np.eye(4))])
    source = dict(folder=str(folder.resolve()), frame=meta['frame'], capture_utc=meta['capture_utc'])
    return points, colors / 255., mask, source
