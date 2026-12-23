"""Check that a selected equipment surface agrees with the MoveIt scene used to plan."""
import numpy as np
from shape_msgs.msg import SolidPrimitive

from grasp_place import matrix
from grasp_search_surfaces import BED_CENTER_Y, BED_ZERO_MM, PRINTERS
from rebot_vr_mock.utm_scene import UPPER_PLATEN_DIAMETER_M


def validate_support_scene(scene, region):
    if region.surface in (None, 'table'):
        # The table is a fixed URDF link. Equipment parts are world objects.
        return
    objects = {obj.id: obj for obj in scene.world.collision_objects}
    center = np.array([region.x, region.y, region.z])
    tolerance = .002  # two millimetres, including mesh discretization

    def require(ok, reason):
        if not ok:
            raise RuntimeError(f'{region.surface}: {reason}; synchronize the MoveIt workcell scene and replan')

    def part(name):
        require(name in objects, f'missing collision object {name}')
        obj = objects[name]
        require(obj.header.frame_id == 'world', f'{name} is outside the world frame')
        return obj

    def mesh(obj):
        require(len(obj.meshes) == len(obj.mesh_poses) == 1 and obj.meshes[0].vertices,
                f'missing {obj.id} mesh geometry')
        return matrix(obj.pose) @ matrix(obj.mesh_poses[0])

    if region.surface in PRINTERS:
        name = 'ax4lab_' + region.surface
        require(name + '_fixed' in objects, 'missing printer enclosure')
        bed = mesh(part(name + '_bed_z'))
        # bed_z mesh is expressed at the model's fully lowered (260 mm) axis position.
        local = np.array([0., BED_CENTER_Y, (BED_ZERO_MM - 260.) / 1000., 1.])
        require(np.allclose((bed @ local)[:3], center, atol=tolerance, rtol=0),
                'printer bed center/height differs from selected surface')
        require(np.allclose(bed[:3, 0], [np.cos(region.yaw), np.sin(region.yaw), 0.], atol=.002)
                and np.allclose(bed[:3, 2], [0., 0., 1.], atol=.002), 'printer bed orientation differs')
    elif region.surface == 'scale_pan':
        require('cas_scale_body' in objects, 'missing scale body')
        pan = part('cas_scale_pan')
        require(len(pan.primitives) == len(pan.primitive_poses) == 1, 'missing pan cylinder')
        shape = pan.primitives[0]
        require(shape.type == SolidPrimitive.CYLINDER and len(shape.dimensions) == 2, 'invalid pan cylinder')
        height, radius = shape.dimensions
        transform = matrix(pan.pose) @ matrix(pan.primitive_poses[0])
        require(np.allclose(transform[:3, 2], [0., 0., 1.], atol=.002)
                and np.allclose((transform @ [0., 0., height/2, 1.])[:3], center, atol=tolerance, rtol=0)
                and np.allclose([region.size, region.depth], 2 * radius, atol=tolerance, rtol=0),
                'pan top or diameter differs from selected surface')
    elif region.surface == 'utm_platen':
        # The UTM exports meshes with world coordinates baked into the vertices.
        # A later MOVE of the crosshead adds a separate CollisionObject.pose.
        for name, z, upper in [('qm100t_fixed', region.z, False),
                               ('qm100t_crosshead', region.z + region.ceiling, True)]:
            obj = part(name)
            transform = mesh(obj)
            vertices = np.array([(p.x, p.y, p.z) for p in obj.meshes[0].vertices])
            points = vertices @ transform[:3,:3].T + transform[:3,3]
            axis = points[np.linalg.norm(points[:,:2] - center[:2], axis=1) < region.size/8]
            require(len(axis), f'no {name} vertices on platen axis')
            # Only the lower half of the static machine has geometry at the platen axis.
            face_z = axis[:,2].min() if upper else axis[:,2].max()
            require(abs(face_z-z) <= tolerance, f'{name} platen height differs')
            rim = points[np.abs(points[:,2]-face_z) < .00005, :2]
            footprint = (UPPER_PLATEN_DIAMETER_M,) * 2 if upper else (region.size, region.depth)
            require(np.allclose((rim.max(0)+rim.min(0))/2, center[:2], atol=tolerance, rtol=0)
                    and np.allclose(np.ptp(rim, axis=0), footprint, atol=tolerance, rtol=0),
                    f'{name} platen footprint differs')
    else:
        raise ValueError(f'Unknown support surface {region.surface}')
