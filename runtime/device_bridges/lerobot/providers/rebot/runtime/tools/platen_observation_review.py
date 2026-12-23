"""Reconcile archived platen returns after a verified empty-platen inspection.

No automatic expiry. The caller owns the idle window and operator approval.
Only the prior depth observation may be retired. Preserve tooling and the ACM.
"""
from copy import copy
from hashlib import sha256
import numpy as np
from moveit_msgs.msg import PlanningScene, CollisionObject
from rosidl_runtime_py.convert import message_to_ordereddict
import json
from shape_msgs.msg import SolidPrimitive
from rebot_vr_mock.gripper_assets import payload_attachments

TARGET = 'utm_platen_other_returns'


def require(condition):
    if not condition:
        raise ValueError('Unverified platen observation or changed planning scene')


def _fingerprint(obj):
    # CDR padding is not stable across serializations. Hash typed values.
    item = copy(obj)
    h = sha256()
    if hasattr(item, 'header'):
        item.header = copy(obj.header)
        item.header.stamp = type(obj.header.stamp)()
    if hasattr(item, 'meshes'):
        item.meshes = []
        for mesh in obj.meshes:
            counts = (len(mesh.vertices), len(mesh.triangles))
            h.update(np.asarray(counts, dtype='<u8').tobytes())
            h.update(np.asarray([(v.x, v.y, v.z) for v in mesh.vertices], dtype='<f8').tobytes())
            h.update(np.asarray([t.vertex_indices for t in mesh.triangles], dtype='<u4').tobytes())
    h.update(json.dumps(message_to_ordereddict(item), sort_keys=True, allow_nan=False).encode())
    return h.hexdigest()


def _protected(scene):
    world = scene.world.collision_objects
    require(not payload_attachments(scene.robot_state))
    require(len({o.id for o in world}) == len(world))
    require(all(o.id and o.id != 'grasp_search_specimen' for o in world))
    return dict(world={o.id: _fingerprint(o) for o in world if o.id != TARGET},
                tooling=sorted((a.link_name, _fingerprint(a.object)) for a in scene.robot_state.attached_collision_objects),
                acm=_fingerprint(scene.allowed_collision_matrix))


def _center(pose):
    q = pose.orientation
    require((q.x, q.y, q.z, abs(q.w)) == (0., 0., 0., 1.))
    p = pose.position
    return np.array([p.x, p.y, p.z])


def observation_diff(scene, expected):
    protected = _protected(scene)
    item, = (o for o in scene.world.collision_objects if o.id == TARGET)
    require(item.header.frame_id == 'world' and item.operation == CollisionObject.ADD
            and not any((item.meshes, item.mesh_poses, item.planes, item.plane_poses,
                         item.subframe_names, item.subframe_poses))
            and np.all(_center(item.pose) == 0))
    rows = []
    for shape, pose in zip(item.primitives, item.primitive_poses, strict=True):
        dims = np.asarray(shape.dimensions)
        require(shape.type == SolidPrimitive.BOX and dims.shape == (3,) and np.all(dims > 0))
        center = _center(pose)
        rows.append([*(center - dims / 2), *(center + dims / 2)])
    expected = np.asarray(expected)
    require(rows and expected.shape == (len(rows), 6) and np.isfinite(expected).all()
            and np.allclose(rows, expected, atol=1e-12, rtol=0))
    diff = PlanningScene(is_diff=True)
    diff.robot_state.is_diff = True
    diff.world.collision_objects = [CollisionObject(id=TARGET, operation=CollisionObject.REMOVE)]
    return diff, protected


def verify_update(scene, protected):
    require(all(o.id != TARGET for o in scene.world.collision_objects))
    require(_protected(scene) == protected)
