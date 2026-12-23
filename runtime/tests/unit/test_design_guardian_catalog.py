"""Guardian checks the family's actual dimensions, not a synthetic sheet."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from agents.core.guardian.agent import GuardianAgent
from agents.design.agent import DesignAgent
from orchestrator.state import Mode, OrchestratorState
from workspaces.design.tool_adapter import generate_tool


@pytest.fixture(scope="module")
def bcc(tmp_path_factory):
    root = tmp_path_factory.mktemp("guardian-bcc")
    state = OrchestratorState(run_id="design", experiment_id="e", mode=Mode.TEST,
                              current_experiment_spec={"geometry_type": "bcc", "specimen_size_mm": [30]*3})
    ctx = SimpleNamespace(paths=SimpleNamespace(memory_root=root))
    prepared = DesignAgent()._prepare_design_payload(state, ctx)
    candidate, = prepared["ranked"]
    request = candidate["geometry_request"]
    assert request["parameters"] == {"cell_size_mm": 10, "strut_diameter_mm": 2}
    result = generate_tool({"geometry_request": request, "output_dir": str(root / "result"),
                            "candidate_id": candidate["candidate_id"], "specimen_id": "bcc-test",
                            "run_id": state.run_id, "experiment_id": state.experiment_id})
    return {**candidate, "specimen_id": "bcc-test", "constraints": prepared["constraints"],
            "geometry_receipt": result["geometry_receipt"], "geometry_result": result}


def test_default_guardian_does_not_reject_or_warn_on_print_duration(bcc):
    for estimate in (115, 242, 430):
        result = GuardianAgent()._validate_design_spec(dict(bcc, expected_print_time_min=estimate), [])
        assert result["status"] == "pass", result


def test_final_bcc_needs_no_flat_wall_or_cell(bcc):
    assert "wall_thickness_mm" not in bcc and "cell_size_mm" not in bcc
    validation = GuardianAgent()._validate_design_spec(bcc, [])
    assert validation["status"] == "pass", validation


@pytest.mark.parametrize("key, value, reason", [
    ("nozzle_diameter_mm", 2.1, "strut_diameter_mm"),
    ("minimum_feature_size_mm", 2.1, "strut_diameter_mm"),
    ("utm_fixture_limit_mm", [30, 29, 30], "utm_fixture_limit_mm"),
    ("max_specimen_size_mm", [30, 30, 29], "max_specimen_size_mm"),
    ("require_flat_compression_faces", True, "top_cap_enabled"),
    ("max_mass_g", 10, "max_mass_g"),
    ("max_print_time_min", 30, "max_print_time_min"),
])
def test_bcc_still_enforces_manufacturing_limits(bcc, key, value, reason):
    spec = {**bcc, "constraints": {**bcc["constraints"], key: value},
            "expected_mass_g": 11, "expected_print_time_min": 31}
    result = GuardianAgent()._validate_design_spec(spec, [])
    assert result["status"] == "fail"
    assert any(reason in text for text in result["reject_reasons"])


@pytest.mark.parametrize("damage", ["provider", "shape", "size", "identity", "hash", "preview", "missing"])
def test_catalog_mismatch_never_falls_back_to_legacy_fields(bcc, damage):
    spec = deepcopy(bcc)
    spec.update(wall_thickness_mm=0.9, cell_size_mm=8)
    if damage == "provider":
        spec["geometry_request"]["geometry_id"] = "unknown"
    elif damage == "shape":
        spec["geometry_type"] = "gyroid"
    elif damage == "size":
        spec["specimen_size_mm"] = [10, 10, 10]
    elif damage == "identity":
        spec["geometry_receipt"]["identity"]["specimen_id"] = "another"
    elif damage == "hash":
        spec["geometry_receipt"]["request_sha256"] = "0" * 64
    elif damage == "preview":
        spec["geometry_receipt"]["quality"] = "preview"
    else:
        del spec["geometry_receipt"]
    assert GuardianAgent()._validate_design_spec(spec, [])["status"] == "fail"


def test_legacy_shape_still_requires_sheet_inputs():
    spec = {"candidate_id": "c", "specimen_id": "s", "geometry_type": "gyroid",
            "specimen_size_mm": [30, 30, 30], "cell_size_mm": 8}
    assert GuardianAgent()._validate_design_spec(spec, [])["status"] == "fail"
