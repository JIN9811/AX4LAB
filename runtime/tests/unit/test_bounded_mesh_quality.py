"""Regression checks for inspecting the exact serialized specimen within a memory budget."""
import hashlib

import numpy as np
import pytest
import trimesh

from mcp_tools import mesh_quality as mq


@pytest.mark.parametrize("case", ["solid", "translated", "reversed", "open", "defects", "flat", "touching"])
def test_chunked_predicates_match_trimesh(case, monkeypatch):
    mesh = trimesh.creation.icosphere(subdivisions=3)
    if case == "translated":
        mesh.apply_translation([0.074, 1e6, -1e6])
    elif case == "reversed":
        mesh.invert()
    elif case == "open":
        mesh.update_faces(np.arange(37, len(mesh.faces)))
    elif case == "defects":
        mesh.faces = np.vstack((mesh.faces, mesh.faces[0], [2, 2, 2], [0, 0, 1]))
    elif case == "flat":
        mesh = trimesh.Trimesh(vertices=[[0, 0, 0], [1, 0, 0], [2, 0, 0], [1, 1e-8, 0], [1, 2e-8, 0]],
                                faces=[[0, 1, 2], [0, 1, 3], [0, 1, 4]], process=False)
    elif case == "touching":
        first = trimesh.creation.box()
        mesh = first + first.copy().apply_translation([1, 1, 1])
        mesh.merge_vertices()
        assert mesh.body_count == 1 and len(mesh.split(only_watertight=False, repair=False)) == 2
    expected_mask = mesh.nondegenerate_faces()
    expected_volume = float(mesh.volume)
    counts = np.bincount(mesh.edges_unique_inverse)
    expected = dict(
        watertight=bool(mesh.is_watertight), winding_consistent=bool(mesh.is_winding_consistent),
        boundary_edges=int((counts == 1).sum()), non_manifold_edges=int((counts > 2).sum()),
        disconnected_components=mesh.body_count, duplicate_faces=int((~mesh.unique_faces()).sum()),
        degenerate_faces=int((~expected_mask).sum()), volume_mm3=expected_volume, bbox=mesh.extents.tolist(),
    )
    monkeypatch.setattr(mq, "_FACE_CHUNK", 13)
    sample = mesh.copy()
    np.testing.assert_array_equal(mq.nondegenerate_mask(sample), expected_mask)
    assert mq.signed_volume(sample).hex() == expected_volume.hex()
    report = mq._report(sample)
    assert {key: report[key] for key in expected} == expected
    if case in {"flat", "open", "defects", "reversed"}:
        assert not report["ok"]


def test_exact_file_validation_does_not_compute_inertia_or_copy_entire_file(tmp_path, monkeypatch):
    from workspaces.design.meshing import validate_mesh
    stl = tmp_path / "original.stl"
    trimesh.creation.icosphere(subdivisions=3).export(stl)
    digest = hashlib.sha256(stl.read_bytes()).hexdigest()

    def fail(*args, **kwargs):
        pytest.fail("This read-only check does not need an inertia matrix or another copy of the STL")

    monkeypatch.setattr(trimesh.triangles, "mass_properties", fail)
    monkeypatch.setattr(type(stl), "read_bytes", fail)
    for checked in (mq.inspect_stl(stl), validate_mesh(stl, [2] * 3)):
        assert checked["ok"]
        assert checked["stl_sha256"] == digest
    with stl.open("rb") as stream:
        assert hashlib.file_digest(stream, "sha256").hexdigest() == digest


def test_presence_of_degenerate_and_duplicate_faces_still_requires_cleanup(tmp_path, monkeypatch):
    source = trimesh.creation.box()
    source.faces = np.vstack((source.faces, source.faces[0], [0, 0, 1]))
    stl = tmp_path / "duplicate-and-degenerate.stl"
    source.export(stl)
    monkeypatch.setattr(mq, "_FACE_CHUNK", 3)
    before = mq.inspect_stl(stl)
    assert not before["ok"]
    result = mq.finalize_generated_stl(stl, [1, 1, 1])
    assert result["removed_degenerate_faces"] == result["removed_duplicate_faces"] == 1
    assert result["final_validation"] == mq.inspect_stl(stl, [1, 1, 1])
    assert result["final_validation"]["ok"]


@pytest.mark.parametrize("case", ["box", "nearby", "zero", "fragments", "sphere"])
def test_binary_stl_reuses_identical_points_before_normal_processing(tmp_path, case, monkeypatch):
    mesh = trimesh.creation.icosphere(subdivisions=3) if case == "sphere" else trimesh.creation.box()
    if case == "fragments":
        mesh = mesh + mesh.copy().apply_translation([2, 2, 2])
    if case in {"nearby", "zero"}:
        mesh.apply_translation([.5, .5, .5])
        mesh = trimesh.Trimesh(vertices=np.vstack((mesh.vertices, [2e-9 if case == "nearby" else -0., 0., 0.])),
                               faces=np.vstack((mesh.faces, [8, 1, 2], [1, 2, 3])), process=False)
    source = tmp_path / "part.stl"
    mesh.export(source)
    reference = trimesh.load_mesh(source, process=False)
    before = len(reference.vertices)
    reference.process(validate=False)
    direct = trimesh.load_mesh(source, process=True)
    calls = []
    original = trimesh.Trimesh.process

    def observe(self, *args, **kwargs):
        calls.append(len(self.vertices))
        return original(self, *args, **kwargs)

    monkeypatch.setattr(trimesh.Trimesh, "process", observe)
    monkeypatch.setattr(mq, "_FACE_CHUNK", 3)
    result = mq._load_stl(source)
    assert calls and max(calls) < before
    np.testing.assert_array_equal(result.faces, reference.faces)
    np.testing.assert_array_equal(result.vertices, reference.vertices)
    np.testing.assert_array_equal(result.face_normals, reference.face_normals)
    np.testing.assert_array_equal(result.face_attributes["stl"], reference.face_attributes["stl"])
    assert result.export(file_type="stl") == reference.export(file_type="stl")
    assert result.export(file_type="stl") == direct.export(file_type="stl")


def test_large_ascii_still_uses_original_decoder(tmp_path, monkeypatch):
    path = tmp_path / "cube.stl"
    mesh = trimesh.creation.box()
    mesh.export(path, file_type="stl_ascii")
    monkeypatch.setattr(mq, "_FACE_CHUNK", 1)
    assert mq.inspect_stl(path)["volume_mm3"] == 1.0


def test_nonfinite_serialized_coordinate_is_rejected_before_welding(tmp_path, monkeypatch):
    path = tmp_path / "invalid.stl"
    data = bytearray(trimesh.creation.box().export(file_type="stl"))
    data[96:100] = np.array([np.nan], dtype="<f4").tobytes()
    path.write_bytes(data)
    monkeypatch.setattr(mq, "_FACE_CHUNK", 1)
    assert mq.inspect_stl(path)["reject_reasons"] == ["mesh_unreadable"]


def test_parallel_corner_and_face_partitions_preserve_first_occurrences(monkeypatch):
    monkeypatch.setattr(mq, "_thread_count", lambda _: 6)
    rng = np.random.default_rng(123)
    vertices = rng.normal(size=(4096, 3)).astype(np.float32)
    vertices[:2] = [[0., 0., 0.], [-0., 0., 0.]]
    corners = np.vstack([vertices, vertices[::-1], vertices[::3]])
    first, inverse = mq._corner_indices(corners)
    np.testing.assert_array_equal(first, np.arange(len(vertices)))
    np.testing.assert_array_equal(corners[first][inverse].view("u4"), corners.view("u4"))
    faces = rng.integers(len(vertices), size=(4096, 3))
    mesh = trimesh.Trimesh(vertices=vertices, faces=np.vstack([faces, faces[::-1, ::-1]]), process=False)
    np.testing.assert_array_equal(mq.unique_face_mask(mesh), mesh.unique_faces())


def test_unchanged_stl_reuses_inspection_but_changed_bytes_are_reloaded(tmp_path, monkeypatch):
    from workspaces.design.meshing import validate_mesh
    path = tmp_path / "part.stl"
    box = trimesh.creation.box()
    box.export(path)
    calls = []
    original = mq._load_stl

    def load(filename):
        calls.append(filename)
        return original(filename)

    monkeypatch.setattr(mq, "_load_stl", load)
    inspection = mq.SerializedInspection()
    original_report = inspection.read(path, [1] * 3)
    assert validate_mesh(path, [1] * 3, inspection=inspection)["ok"]
    assert len(calls) == 1 and "within_envelope" not in original_report
    box.update_faces(np.arange(len(box.faces) - 1))
    box.export(path)
    result = validate_mesh(path, [1] * 3, inspection=inspection)
    assert len(calls) == 2 and "mesh_not_watertight" in result["reject_reasons"]
