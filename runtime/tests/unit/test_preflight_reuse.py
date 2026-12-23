"""One manufacturing decision may reuse a measurement, never a supplied verdict."""
from hashlib import sha256

import pytest
import trimesh

from mcp_tools import wall_thickness
from mcp_tools.mock_tools import _check_manufacturability


def sample(path, radius):
    trimesh.creation.icosphere(subdivisions=2, radius=radius).export(path)


@pytest.fixture
def measurements(monkeypatch):
    run = wall_thickness.inspect_wall_thickness
    calls = []

    def record(*args, **kwargs):
        data = run(*args, **kwargs)
        calls.append(data)
        return data

    monkeypatch.setattr(wall_thickness, "inspect_wall_thickness", record)
    return calls


@pytest.mark.parametrize("nozzle,repeats", [(.4, 1), (.5, 2)])
def test_preflight_shares_only_identical_wall_requests(tmp_path, measurements, nozzle, repeats):
    path = tmp_path / "test.stl"
    sample(path, 5.)
    payload = {"stl_path": str(path), "require_printability": True, "material": "PLA",
               "wall_probe": {"status": "pass"}, "wall_thickness_verification": {"status": "pass"},
               "constraints": {"geometry_type": "gyroid", "relative_density": .3,
                               "cell_size_mm": 6, "minimum_feature_size_mm": .4, "nozzle_diameter_mm": nozzle,
                               "material": "PLA", "layer_height_mm": .2, "specimen_size_mm": [20.] * 3}}
    for round_index in range(2):
        result = _check_manufacturability(payload)
        wall = result["printing_requirements"]["checks"]["wall"]
        assert wall["stl_sha256"] == sha256(path.read_bytes()).hexdigest()
        assert wall["required_minimum_mm"] == nozzle
        assert wall["status"] == "pass" and wall["sample_count"] > 0
        assert wall == measurements[-1]
        assert len(measurements) == repeats * (round_index + 1)


def test_shared_measurement_handles_file_replacement_and_rejects_mutable_results(tmp_path, measurements):
    path = tmp_path / "test.stl"
    sample(path, 5.)
    probe = wall_thickness.preflight_probe()
    first = probe(path, .4)
    digest = first["stl_sha256"]
    first["status"] = "spoof"
    assert probe(str(path), .4)["status"] == "pass"
    assert len(measurements) == 1
    sample(path, 4.)
    assert probe(path, .4)["stl_sha256"] != digest
    assert len(measurements) == 2
    probe(path, .4, exclude_crop=False)
    assert len(measurements) == 3
    path.unlink()
    assert probe(path, .4)["status"] == "unverified"
    assert len(measurements) == 4


def test_unverified_is_never_reused(tmp_path, measurements):
    probe = wall_thickness.preflight_probe()
    path = tmp_path / "test.stl"
    trimesh.creation.box(extents=[8., 8., 8.]).export(path)
    assert probe(path, .4)["reason"] == "no_interior_sheet_faces"
    assert probe(path, .4)["reason"] == "no_interior_sheet_faces"
    assert probe(path, .4, exclude_crop=False)["status"] == "pass"
    assert len(measurements) == 3
