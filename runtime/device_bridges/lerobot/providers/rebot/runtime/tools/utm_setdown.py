"""One measured placement for the next Auto Reset. Never cache a motion."""
import json
import numpy as np

from grasp_mtc_bridge import _pose


def setdown(placement, actual, region):
    """Keep the resting height and apply the FK error once, in world XY."""
    box = np.array(placement['utm']['object_settled'], dtype=float)
    tip = np.array(placement['utm']['final'], dtype=float)
    if actual is not None:
        delta = actual[:2, 3] - tip[:2, 3]
        box[:2, 3] += delta
        tip[:2, 3] += delta
    return dict(box_world=box.tolist(), dimensions_m=np.asarray(placement['dimensions']).tolist(),
                tcp=tip.tolist(), platen=[region.x, region.y, region.z], measured=actual is not None)


def remember(node, value):
    """Replace on release, invalidate on pickup. Logging must not block motion."""
    node.utm_setdown = value
    try:
        path = node.a.output / 'utm-setdown.json'
        if value is None:
            path.unlink(missing_ok=True)
        else:
            tmp = path.with_suffix('.tmp')
            tmp.write_text(json.dumps(value, allow_nan=False))
            tmp.replace(path)
    except (AttributeError, OSError, ValueError):
        pass


def recall(node):
    if hasattr(node, 'utm_setdown'):
        return node.utm_setdown
    try:
        return json.loads((node.a.output / 'utm-setdown.json').read_text())
    except (AttributeError, OSError, ValueError):
        return None


def _hint(node, region):
    hint = recall(node)
    if not hint:
        return None
    box, tip, dims = (np.asarray(hint[k], dtype=float) for k in ('box_world','tcp','dimensions_m'))
    if (box.shape != (4,4) or tip.shape != (4,4) or dims.shape != (3,)
            or not all(np.isfinite(x).all() for x in (box,tip,dims)) or np.any(dims <= 0.)
            or not np.allclose([region.x,region.y,region.z], hint['platen'], atol=.001, rtol=0)
            or not region.contains(box[:3,3]) or not region.contains(tip[:3,3])):
        return None
    return hint, box, tip, dims


def release_choices(node, region, *, observation=None, start=0):
    """Run the previous release in reverse at the live D405 specimen center."""
    data = _hint(node, region)
    if data is None:
        return [], {}
    _, box, tip, dims = data
    if observation is not None:
        # Use the measured center, retaining the known insertion depth, pitch
        # and height of the release. X/Y compression permutes the box axes.
        center = observation[:2,3] - box[:2,3]
        if np.linalg.norm(center) > .5 * max(dims):
            return [], {}
        tip[:2,3] += center
    choices, targets = [], {}
    for gap in (.08, .06, .04):
        pre = tip.copy()
        pre[:3,3] -= gap * tip[:3,0]
        if region.approach_clear(tip, pre):
            index = start + len(choices)
            choices.append(dict(index=index, pregrasp=_pose(pre), grasp=_pose(tip)))
            targets[index] = (-1, tip, False, gap)
    return choices, targets


def coordinate_pick(node, region, reason):
    """Reuse the last release as a new grasp goal, with the normal MTC scene."""
    from grasp_search import filter_platen_glare, platen_body, platen_edge_resolver
    data = _hint(node, region)
    if data is None:
        return None
    hint, box, tip, dims = data
    # Keep the registered wrist cloud, including secondary collision objects.
    # Only replace the missing contact, never reinterpret a second object.
    if len(node.capture_frames) != 1:
        return None
    frame, = node.capture_frames
    camera = frame['world_camera']
    world = frame['xyz'] @ camera[:3,:3].T + camera[:3,3]
    within = np.flatnonzero(region.contains(world))
    points = world[within]
    top = box[:3,3].copy()
    top[2] += .5 * (np.abs(box[2,:3]) @ dims)
    obstacles, indices = [], []
    from pathlib import Path
    with np.load(Path(frame['source'])/'rgbd.npz') as data:
        valid, color = data['mask'], data['color']
        edges = platen_edge_resolver(node, world, valid, color, frame['target'], within)
        try:
            main = platen_body(points, [top], obstacles=obstacles, obstacle_indices=indices,
                               optical_edges=edges)
        except ValueError:
            return None
        node.platen_obstacles = obstacles
        node.candidates = []
        filter_platen_glare(node, world, valid, color, frame['target'],
                            [within[idx] for idx in indices])
    # Failed grasp assignment does not invalidate a good RGB-D silhouette.
    measured = np.count_nonzero(frame['target'][within[main]]) >= max(45, .5 * main.sum())
    specimen = node.pick_world_object(apply=False, measured_fingers_only=True,
                                      cad_geometry=None if measured else hint)
    choices, targets = release_choices(node, region, observation=node.specimen_world)
    if not choices:
        return None
    node.log('UTM_SETDOWN_FALLBACK', reason=reason, measured=hint['measured'],
             coordinates_m=node.specimen_world[:3,3].tolist(), obstacle_count=len(obstacles))
    return specimen, choices, targets, int(main.sum())
