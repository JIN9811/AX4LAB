#!/usr/bin/env python3
"""Preserve the original AMS round dome and close only its front opening."""
import json
import numpy as np
import trimesh
from model import ROOT, load_model, pose_transforms, collision_parts


def unique_vertices(vertices):
    return np.unique(np.round(vertices, 9), axis=0)


def main():
    params, links, parts = load_model()
    by = {p['name']: p for p in parts}
    base = params['dimensions']['ams_base_height_mm']['value']
    hinge = np.asarray(links['ams_lid']['origin'])
    scale = np.array([1., 1., 226 / 226.2])
    for name in ('g20_b000', 'g10_b008', 'g10_b009'):
        raw = json.loads((ROOT / 'sources/converted' / (name + '.json')).read_text())
        expected = ((np.asarray(raw['vertices_mm']) - [0, 0, 481]) * scale + [0, 0, base]) / 1000 - hinge
        assert np.array_equal(unique_vertices(by[name]['vertices']), unique_vertices(expected)), name + ' dome was reshaped'
        assert by[name]['link'] == 'ams_lid'
    panel = by['ams_front_infill']
    mesh = trimesh.Trimesh(panel['vertices'], panel['faces'], process=True)
    assert mesh.is_watertight and mesh.volume > 0
    assert panel['link'] == 'ams_lid' and panel['opacity'] < .2 and panel['transmission'] > .9
    world = panel['vertices'] + hinge
    lo, hi = world.min(axis=0), world.max(axis=0)
    assert abs(lo[1] + .103) < 1e-9 and hi[1] >= -.05
    assert abs(lo[0] + .1785) < 1e-9 and abs(hi[0] - .1785) < 1e-9
    assert np.isclose(hi[2], hinge[2]) and hi[2] - lo[2] > .002
    # The middle of the old front gap is now physically covered.
    point = np.array([0., -.075, (lo[2] + hi[2]) / 2]) - hinge
    assert np.all(np.einsum('ij,ij->i', point - mesh.triangles[:, 0], mesh.face_normals) <= 1e-9)
    assert 'ams_front_infill' in {c['name'] for c in collision_parts(parts)}
    assert params['default_pose']['ams_lid_deg'] == 0
    for angle in (0, 45, 80):
        _, transforms = pose_transforms(links, params['default_pose'] | {'ams_lid_deg': angle})
        t = transforms['ams_lid']
        for name in ('g20_b000', 'ams_front_infill'):
            transformed = trimesh.transform_points(by[name]['vertices'], t)
            assert np.isfinite(transformed).all()
    print(json.dumps({'original_dome_and_trims': 'unchanged', 'front_gap_closed_mm': 53,
                      'transparent_lid_panel': 'watertight, same hinge and collision geometry',
                      'lid_poses_deg': [0, 45, 80]}, indent=2))


if __name__ == '__main__':
    main()
