import numpy as np

from printer_collision_cloud import cell_mesh, wall_cells


def test_measured_wall_excludes_bed_target_and_depth_discontinuity():
    # A vertical back wall, with an unseen central hole and a masked specimen.
    x, z = np.meshgrid(np.linspace(-.2, .2, 200), np.linspace(.04, .4, 180))
    xyz = np.stack((x, np.full_like(x, .18), z), axis=2)
    valid = np.ones(x.shape, dtype=bool); valid[60:120, 70:130] = False
    target = np.zeros_like(valid); target[20:60, 20:60] = True
    camera = np.eye(4); body = np.eye(4)
    cells, size, points = wall_cells(xyz, valid, target, camera, body, .1)
    assert len(cells) > 100 and points > 5000
    centers = (cells + .5) * size
    assert not ((abs(centers[:, 0]) < .04) & (centers[:, 2] > .18) & (centers[:, 2] < .25)).any()
    assert (centers[:, 1] > .16).all()  # no front-opening hull
    # The horizontal bed is represented by the existing support, never a wall.
    xyz[..., 1] = z; xyz[..., 2] = .1
    assert len(wall_cells(xyz, valid, target, camera, body, .1)[0]) == 0


def test_voxel_mesh_is_closed_and_transformed_without_internal_faces():
    body = np.eye(4); body[:3, 3] = [1, 2, 3]
    vertices, faces = cell_mesh(np.array([[0, 0, 0], [1, 0, 0]]), .01, body)
    assert len(faces) == 20
    np.testing.assert_allclose(vertices.min(axis=0), [1, 2, 3])
    np.testing.assert_allclose(vertices.max(axis=0), [1.02, 2.01, 3.01])
    edges = np.sort(np.concatenate([faces[:, [0,1]], faces[:, [1,2]], faces[:, [2,0]]]), axis=1)
    assert (np.unique(edges, axis=0, return_counts=True)[1] == 2).all()


def test_empty_view_emits_no_geometry():
    xyz = np.full((20, 20, 3), np.nan)
    mask = np.zeros((20, 20), dtype=bool)
    cells, size, points = wall_cells(xyz, mask, mask, np.eye(4), np.eye(4), .1)
    v, f = cell_mesh(cells, size, np.eye(4))
    assert not len(v) and not len(f) and points == 0
