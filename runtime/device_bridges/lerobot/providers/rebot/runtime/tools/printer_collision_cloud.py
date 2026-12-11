"""Small, observed-only wall meshes from the same D405 exposure used for picking."""
import json
from pathlib import Path

import numpy as np
from scipy.ndimage import binary_dilation, label

from printer_graspnet import transform


def wall_cells(xyz, valid, target, world_camera, world_body, bed_z, *, resolution=.01):
    """Keep connected vertical surfaces, never a convex hull across the opening."""
    camera_body = np.linalg.inv(transform(world_body)) @ transform(world_camera)
    p = xyz @ camera_body[:3, :3].T + camera_body[:3, 3]
    valid = valid & np.isfinite(p).all(axis=2) & ~binary_dilation(target, iterations=3)
    # Outside the printer is robot/cabling; horizontal surfaces belong to the
    # registered bed, not the wall layer. Keep the existing enclosure as well.
    valid &= ((np.abs(p[..., 0]) < .255) & (p[..., 1] > -.245) & (p[..., 1] < .245)
              & (p[..., 2] > max(.015, bed_z - .04)) & (p[..., 2] < .55))
    dx, dy = p[1:-1, 2:] - p[1:-1, :-2], p[2:, 1:-1] - p[:-2, 1:-1]
    normal = np.cross(dx, dy)
    length = np.linalg.norm(normal, axis=2)
    # Do not turn depth discontinuities or a view of a specimen edge into walls.
    vertical = (length > 1e-9) & (np.abs(normal[..., 2]) < .45 * length)
    vertical &= (np.linalg.norm(dx, axis=2) < .015) & (np.linalg.norm(dy, axis=2) < .015)
    vertical &= valid[1:-1, 1:-1] & valid[:-2, 1:-1] & valid[2:, 1:-1] & valid[1:-1, :-2] & valid[1:-1, 2:]
    components, count = label(vertical)
    sizes = np.bincount(components.ravel())
    keep = np.flatnonzero(sizes >= 80)
    keep = keep[keep != 0]
    points = p[1:-1, 1:-1][np.isin(components, keep)]
    # Bound triangle cost by coarsening occupied cells, never by dropping walls.
    while True:
        cells, counts = np.unique(np.floor(points / resolution).astype(np.int32), axis=0, return_counts=True)
        cells = cells[counts >= 3]
        if len(cells) <= 2200 or resolution >= .04:
            return cells, resolution, len(points)
        resolution *= 2


def cell_mesh(cells, resolution, world_body):
    """Emit only the exposed faces of occupied cubes, with shared vertices."""
    occupied = {tuple(c) for c in cells}
    faces = []
    for c in sorted(occupied):
        for axis in range(3):
            u, v = (axis + 1) % 3, (axis + 2) % 3
            for direction in (-1, 1):
                neighbor = list(c); neighbor[axis] += direction
                if tuple(neighbor) in occupied:
                    continue
                corners = []
                for a, b in ((0, 0), (1, 0), (1, 1), (0, 1)):
                    q = list(c); q[axis] += direction > 0; q[u] += a; q[v] += b
                    corners.append(tuple(q))
                if direction < 0:
                    corners.reverse()
                faces.append(corners)
    vertices, triangles, ids = [], [], {}
    for face in faces:
        indices = []
        for p in face:
            if p not in ids:
                ids[p] = len(vertices); vertices.append(p)
            indices.append(ids[p])
        a, b, c, d = indices
        triangles.extend(((a, b, c), (a, c, d)))
    body = transform(world_body)
    xyz = np.asarray(vertices, dtype=float).reshape(-1, 3) * resolution
    return xyz @ body[:3, :3].T + body[:3, 3], np.asarray(triangles, dtype=np.int32).reshape(-1, 3)


def update_printer_walls(node, folder, printer, layout, mask, *, metadata=None):
    """One public PlanningScene update per capture; an empty view keeps old walls."""
    from geometry_msgs.msg import Point, Pose
    from shape_msgs.msg import Mesh, MeshTriangle
    from moveit_msgs.msg import CollisionObject, PlanningScene
    from moveit_msgs.srv import ApplyPlanningScene

    folder = Path(folder)
    meta = metadata or json.loads((folder / 'metadata.json').read_text())
    entity = next(e for e in layout['entities'] if e['id'] == printer)
    body = np.asarray(entity['world_transform'])
    from grasp_search_surfaces import BED_ZERO_MM
    bed_z = (BED_ZERO_MM - entity['state']['bed_down_mm']) / 1000.
    with np.load(folder / 'rgbd.npz', allow_pickle=False) as frame:
        cells, resolution, points = wall_cells(frame['xyz'], frame['mask'], mask,
                                               meta['world_camera'], body, bed_z)
    vertices, faces = cell_mesh(cells, resolution, body)
    report = dict(object_id=f'observed_{printer}_walls', source_capture=str(folder.resolve()),
                  frame='world', layout_revision=layout['revision'], camera_calibrated=meta.get('calibrated') is True,
                  points=points, cells=len(cells), triangles=len(faces), resolution_m=resolution, applied=False)
    if len(cells) >= 12:
        obj = CollisionObject(id=report['object_id'], operation=CollisionObject.ADD)
        obj.header.frame_id = 'world'
        from scipy.spatial.transform import Rotation
        obj.pose.position = Point(x=float(body[0, 3]), y=float(body[1, 3]), z=float(body[2, 3]))
        q = Rotation.from_matrix(body[:3, :3]).as_quat()
        obj.pose.orientation.x, obj.pose.orientation.y, obj.pose.orientation.z, obj.pose.orientation.w = map(float, q)
        local_vertices = (vertices - body[:3, 3]) @ body[:3, :3]
        obj.meshes = [Mesh(vertices=[Point(x=float(x), y=float(y), z=float(z)) for x, y, z in local_vertices],
                           triangles=[MeshTriangle(vertex_indices=[int(i) for i in face]) for face in faces])]
        pose = Pose(); pose.orientation.w = 1.; obj.mesh_poses = [pose]
        scene = PlanningScene(is_diff=True); scene.robot_state.is_diff = True
        scene.world.collision_objects = [obj]
        if not node.pick_service(node.pick_apply, ApplyPlanningScene.Request(scene=scene)).success:
            raise RuntimeError('MoveIt rejected the observed printer wall mesh')
        report['applied'] = True
        np.savez_compressed(folder / 'collision-walls.npz', vertices=vertices, triangles=faces)
    (folder / 'collision-walls.json').write_text(json.dumps(report, indent=2) + '\n')
    node.log('PRINTER_COLLISION_WALLS', **report)
    return report
