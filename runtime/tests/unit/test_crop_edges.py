"""A zero area T-junction is a subdivision. A nonzero opening is never one."""

import numpy as np
import pytest
import trimesh

from mcp_tools.mesh_quality import inspect_stl


def split_box(*, gap=0.0, reverse=False):
    box = trimesh.creation.box(extents=[10, 10, 10])
    # Split one side of a shared edge without splitting its neighbour.
    a, b, c = map(int, box.faces[0])
    if np.count_nonzero(box.vertices[a] != box.vertices[b]) != 1:
        a, b, c = b, c, a
    assert np.count_nonzero(box.vertices[a] != box.vertices[b]) == 1
    middle = box.vertices[a] + (box.vertices[b] - box.vertices[a]) * 2e-6
    middle[np.flatnonzero(box.vertices[a] == box.vertices[b])[0]] += gap
    new = len(box.vertices)
    halves = [[a, new, c], [new, b, c]]
    if reverse:
        halves = [row[::-1] for row in halves]
    return trimesh.Trimesh(
        vertices=np.vstack((box.vertices, middle)),
        faces=np.vstack((box.faces[1:], halves)),
        process=False,
    )


def test_split_only_the_long_edge_using_the_existing_vertex(tmp_path):
    from mcp_tools.mesh_quality import conform_crop_edges

    mesh = split_box()
    before = mesh.vertices.copy(), mesh.bounds.copy(), mesh.area, mesh.volume, len(mesh.faces)
    assert not mesh.is_watertight
    assert conform_crop_edges(mesh) == 1
    assert len(mesh.faces) == before[4] + 1
    assert np.array_equal(before[0], mesh.vertices)
    assert np.array_equal(before[1], mesh.bounds)
    assert mesh.area == pytest.approx(before[2], rel=1e-14)
    assert mesh.volume == pytest.approx(before[3], rel=1e-14)
    assert conform_crop_edges(mesh) == 0
    path = tmp_path / "aligned.stl"
    mesh.export(path)
    verified = inspect_stl(path, [10] * 3)
    assert verified["ok"] and verified["watertight"] and verified["winding_consistent"]


@pytest.mark.parametrize("fault", ["gap", "winding", "hole", "interior", "nonmanifold"])
def test_never_fill_openings_reorient_faces_or_join_unrelated_bodies(fault):
    from mcp_tools.mesh_quality import conform_crop_edges

    mesh = split_box(gap=1e-7 if fault == "gap" else 0.0, reverse=fault == "winding")
    if fault == "hole":
        mesh.faces = mesh.faces[:-2]
    if fault == "interior":
        mesh = trimesh.util.concatenate([mesh, trimesh.creation.box(extents=[18.0] * 3)])
    if fault == "nonmanifold":
        mesh.faces = np.vstack((mesh.faces, mesh.faces[-1]))
    before = mesh.faces.copy()
    assert conform_crop_edges(mesh) == 0
    assert np.array_equal(before, mesh.faces)
    assert not mesh.is_watertight


def test_duplicate_endpoint_is_not_a_subdivision():
    from mcp_tools.mesh_quality import conform_crop_edges

    mesh = split_box()
    mesh.vertices[-1] = mesh.vertices[mesh.faces[-2, 0]]
    before = mesh.faces.copy()
    assert conform_crop_edges(mesh) == 0
    assert np.array_equal(before, mesh.faces)
