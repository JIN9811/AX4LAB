"""Explicit crop-fragment cleanup must preserve the design and strict default."""
import hashlib
import json

import numpy as np
import pytest
import trimesh

from workspaces.design.catalog import DesignCatalog
from workspaces.design.engine import generate_geometry, normalize_request, request_sha256
from workspaces.design import meshing


def request(**kw):
    return dict(module_id='metamaterial_unit_cell_designer', geometry_id='gyroid', provider_version='1.0.0',
                representation='network_negative', parameters={'cell_size_mm':12},
                specimen_size_mm=[50]*3, resolution=128, **kw)


def test_gyroid_cell_12_removes_only_corner_and_preserves_raw_evidence(tmp_path):
    receipt = generate_geometry(request(boundary_cleanup=True), tmp_path/'result',
                                identity={}, catalog=DesignCatalog())
    report = receipt['provider_metadata']['boundary_cleanup']
    assert receipt['checks']['component_count'] == 1
    assert report['removed_components'] == 1
    assert report['removed_volume_mm3'] == pytest.approx(4.46033, abs=.01)
    assert report['removed_volume_fraction'] < .0001
    raw = tmp_path/'result/geometry_original.stl'
    original = trimesh.load_mesh(raw, process=True)
    assert len(original.split(only_watertight=False)) == 2
    assert not meshing.validate_mesh(raw, [50]*3)['ok']
    assert receipt['artifacts']['original_stl']['sha256'] == hashlib.sha256(raw.read_bytes()).hexdigest()
    final = trimesh.load_mesh(tmp_path/'result/geometry.stl', process=True)
    largest = max(original.split(only_watertight=False), key=lambda m:m.volume)
    # Exact triangles, not merely a similar volume: no smoothing or rescaling.
    def triangles(mesh):
        return sorted(tuple(sorted(map(tuple, t))) for t in mesh.triangles)
    assert triangles(final) == triangles(largest)
    assert receipt['volume_mm3'] == pytest.approx(final.volume)
    assert receipt['request']['parameters']['cell_size_mm'] == 12


def test_cleanup_is_explicit_and_not_a_legacy_request_hash_change():
    catalog = DesignCatalog()
    strict = normalize_request(request(), catalog)
    assert 'boundary_cleanup' not in strict
    assert normalize_request(request(boundary_cleanup=False), catalog) == strict
    cleaned = normalize_request(request(boundary_cleanup=True), catalog)
    assert cleaned['boundary_cleanup'] is True
    assert request_sha256(cleaned) != request_sha256(strict)
    for invalid in ['true', 1, None, {}]:
        with pytest.raises(ValueError, match='boundary_cleanup'):
            normalize_request(request(boundary_cleanup=invalid), catalog)


def fixture_mesh(tmp_path, kind):
    main = trimesh.creation.box(extents=[10,10,10])
    # Remove a corner from the main fixture by using a tetrahedron spanning the envelope.
    main = trimesh.Trimesh(vertices=[[-5,-5,-5],[5,-5,-5],[-5,5,-5],[-5,-5,5]],
        faces=[[0,2,1],[0,1,3],[0,3,2],[1,2,3]], process=True)
    side = .1 if kind != 'large' else 2
    small = trimesh.creation.box(extents=[side]*3)
    small.apply_translation([5-side/2]*3 if kind != 'interior' else [0,0,0])
    if kind == 'cavity':
        small.invert()
    if kind == 'extent':
        small.apply_translation([1,0,0])
    if kind == 'open':
        small.update_faces(np.arange(len(small.faces)-1))
    mesh = trimesh.util.concatenate([main,small])
    path = tmp_path/'geometry.stl'
    mesh.export(path)
    return path


def test_tiny_boundary_piece_removed_without_touching_the_main_mesh(tmp_path):
    path = fixture_mesh(tmp_path, 'small')
    report = meshing.cleanup_boundary_fragments(path, [10]*3)
    assert report['removed_components'] == 1
    assert report['removed_volume_mm3'] == pytest.approx(.001, rel=1e-4)
    assert meshing.validate_mesh(path, [10]*3)['ok']


def test_cleanup_never_reuses_a_writer_check_for_different_stl_bytes(tmp_path):
    from mcp_tools.mesh_quality import inspect_stl
    path = fixture_mesh(tmp_path, 'small')
    writer_check = inspect_stl(path, [10]*3)
    path = fixture_mesh(tmp_path, 'open')
    before = path.read_bytes()
    with pytest.raises(ValueError, match='STL'):
        meshing.cleanup_boundary_fragments(path, [10]*3, writer_check=writer_check)
    assert path.read_bytes() == before


@pytest.mark.parametrize('kind', ['large','interior','cavity','extent','open'])
def test_cleanup_does_not_hide_nontrivial_or_invalid_geometry(tmp_path, kind):
    path = fixture_mesh(tmp_path, kind)
    before = path.read_bytes()
    report = meshing.cleanup_boundary_fragments(path, [10]*3)
    assert report['removed_components'] == 0
    assert path.read_bytes() == before
    assert not meshing.validate_mesh(path, [10]*3)['ok']


def test_just_inside_fragment_is_not_a_boundary_fragment(tmp_path):
    path = fixture_mesh(tmp_path, 'small')
    parts = trimesh.load_mesh(path).split(only_watertight=False)
    small = min(parts, key=lambda m:m.volume)
    small.apply_translation([-0.000005]*3)
    trimesh.util.concatenate(parts).export(path)
    before = path.read_bytes()
    report = meshing.cleanup_boundary_fragments(path, [10]*3)
    assert report['removed_components'] == 0
    assert path.read_bytes() == before


def test_vertex_attached_material_is_not_removed_along_with_detached_speck(tmp_path):
    path = fixture_mesh(tmp_path, 'small')
    parts = trimesh.load_mesh(path).split(only_watertight=False)
    attached = trimesh.Trimesh(vertices=[[5,-5,-5],[5,-4.9,-5],[5,-5,-4.9],[4.98,-4.9,-4.9]],
        faces=[[0,2,1],[0,1,3],[0,3,2],[1,2,3]], process=True)
    if attached.volume < 0:
        attached.invert()
    trimesh.util.concatenate([*parts,attached]).export(path)
    original = trimesh.load_mesh(path)
    assert original.body_count == 2
    assert len(original.split(only_watertight=False)) == 3
    before = path.read_bytes()
    report = meshing.cleanup_boundary_fragments(path, [10]*3)
    assert report['removed_components'] == 0
    assert path.read_bytes() == before
