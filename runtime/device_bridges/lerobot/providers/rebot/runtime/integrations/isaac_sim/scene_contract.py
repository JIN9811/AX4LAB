"""Semantic IDs shared with the existing native MTC transfer planner."""


def collision_id(entity, part):
    if 'runtime_group' in part:
        return 'ax4lab_' + entity + '_' + part['runtime_group']
    if entity in ('printer_left', 'printer_right'):
        return 'ax4lab_' + entity + ('_bed_z' if part['link'] == 'bed_z' else '_fixed')
    if entity == 'scale':
        return 'cas_scale_' + part['name']
    if entity == 'utm':
        return {'Fixed': 'qm100t_fixed', 'Crosshead': 'qm100t_crosshead'}.get(
            part['name'], 'qm100t_' + part['name'])
    return 'ax4lab_' + entity


def group_colliders(data):
    groups = {}
    for entity, parts in data.items():
        for part in parts:
            groups.setdefault(collision_id(entity, part), []).append(part)
    return groups


def localize_colliders(data, snapshot):
    """Keep the physical planner's object frames without changing world geometry.

    MTC resolves a CollisionObject ID before TF. Baking world vertices into an
    identity-pose bed therefore makes bed-relative goals relative to world.
    """
    import numpy as np
    frames = {}
    for entity in snapshot['entities']:
        if entity['asset'] != 'printer':
            continue
        fixed = np.asarray(entity['world_transform'], dtype=float)
        bed = fixed.copy()
        bed[:3, 3] += bed[:3, 2] * entity['bed_offset_m']
        frames['ax4lab_' + entity['id'] + '_fixed'] = fixed
        frames['ax4lab_' + entity['id'] + '_bed_z'] = bed
    result = {}
    for name, parts in group_colliders(data).items():
        frame = frames.get(name, np.eye(4))
        local = [{**part, 'vertices': ((np.asarray(part['vertices']) - frame[:3, 3]) @ frame[:3, :3]).tolist()}
                 for part in parts]
        result[name] = frame, local
    return result


def runtime_equipment_colliders(data, snapshot, assets):
    """Use the same collision archives as ax4lab_scene_bridge, at frozen poses.

    These are collision meshes, not a new simplification of render geometry.
    Both PhysX and MoveIt consume this result; the detailed visuals stay intact.
    """
    import json
    import numpy as np
    import sys
    from pathlib import Path
    package = str(Path(__file__).resolve().parents[2] / 'src/rebot_vr_mock')
    if package not in sys.path:
        sys.path.insert(0, package)
    from rebot_vr_mock.desk_clearance import desk_front_vertices
    index=json.loads((assets/'index.json').read_text())
    result=dict(data)
    for entity in snapshot['entities']:
        if entity['asset'] not in index:continue
        parts=[]
        for descriptor in index[entity['asset']]:
            transform=np.asarray(entity['world_transform'],float).copy()
            if descriptor['group']=='bed_z':transform[:3,3]+=transform[:3,2]*entity['bed_offset_m']
            with np.load(assets/(descriptor['key']+'.npz')) as mesh:
                faces=mesh['faces']
                local=desk_front_vertices(entity['asset'],mesh['vertices'],faces)
                vertices=local@transform[:3,:3].T+transform[:3,3]
                parts.append(dict(vertices=vertices.tolist(),triangles=faces.tolist(),
                                  name=descriptor['key'],link=descriptor['group'],
                                  runtime_group=descriptor['group']))
        result[entity['id']]=parts
    return result
