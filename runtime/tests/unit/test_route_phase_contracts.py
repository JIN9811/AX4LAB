"""A composite owner can expose distinct evidence requirements without selecting a graph."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from app.inverse_authoring import _capabilities


COUPON_PHASE = {
    "operation": "compression",
    "purpose": "measure_coupon_response",
    "requires": ["specimen_ref", "approved_window"],
    "produces": ["curve.v1"],
}


def project(tmp_path, phases, *, reverse=False):
    folder = tmp_path / "graphs/modules/sample"
    folder.mkdir(parents=True, exist_ok=True)
    module = {"id": "sample", "handler": "agent.sample_agent", "io_contract": {"phase_contracts": phases},
              "execution_graph": {"edges": [{"source": "hidden", "target": "destination"}]}}
    (folder / "module.yaml").write_text(yaml.safe_dump({"module": module}))
    descriptor = SimpleNamespace(agent_name="sample_agent", describe=lambda: {"capabilities": ["compression"]})
    catalog = SimpleNamespace(active_names=lambda: ["sample_agent"], modules=lambda: [descriptor])
    stages = {"sample": {"owner": "sample_agent"}, "idle": {"owner": None}, "complete": {"owner": None}}
    if reverse:
        stages = dict(reversed(list(stages.items())))
    return _capabilities(tmp_path, catalog, {"graphs": [{"stages": stages, "id": "hidden"}]})[0]["sample"]


def test_phase_evidence_is_bounded_to_owner_independent_of_topology_and_order(tmp_path):
    phases = {"compression_sample": deepcopy(COUPON_PHASE), "calibration": {
        "operation": "compression", "purpose": "calibrate_load", "requires": ["standard_mass"],
        "produces": ["load_check"]}}
    left = project(tmp_path, phases)
    assert left["availability"] == {}
    expected = {**COUPON_PHASE, "requires": sorted(COUPON_PHASE["requires"])}
    assert left["phase_contracts"]["compression_sample"] == expected
    assert list(left["phase_contracts"]) == ["calibration", "compression_sample"]
    phases["compression_sample"]["requires"].reverse()
    assert project(tmp_path, dict(reversed(list(phases.items()))), reverse=True) == left
    assert "phase_contracts" not in project(tmp_path, {})


@pytest.mark.parametrize("changes", [
    {"operation": "foreign_operation"},
    {"purpose": "Go to a specific next stage."},
    {"requires": "specimen_ref"},
    {"requires": ["specimen_ref", "specimen_ref"]},
    {"produces": []},
    {"requires": [f"field{i}" for i in range(9)]},
    {"next_stage": "fabrication"},
])
def test_malformed_phase_cannot_become_planning_evidence(tmp_path, changes):
    with pytest.raises(ValueError, match="phase"):
        project(tmp_path, {"measurement": {**COUPON_PHASE, **changes}})


def test_deployed_owner_phases_distinguish_observation_from_initialization_and_two_verifications():
    modules = Path(__file__).resolve().parents[2] / "graphs/modules"
    def phases(name):
        return yaml.safe_load((modules / name / "module.yaml").read_text())["module"]["io_contract"]["phase_contracts"]
    bo = phases("bo")
    assert "bo_observation.v1" not in bo["initial_design"]["requires"]
    assert "bo_observation.v1" in bo["observation_conditioned_design"]["requires"]
    assert phases("equipment")["compression_after_transfer"]["requires"] != phases("equipment")["disconnected_preflight"]["requires"]
    vision = phases("vision")
    assert set(vision["verify_placement"]["produces"]).isdisjoint(vision["verify_clearance"]["produces"])
    assert "post_place_interlock" in vision["verify_placement"]["requires"]
    assert "utm_clear_execution" in vision["verify_clearance"]["requires"]
    assert phases("manipulation")["post_test_disposal"]["operation"] == "tested_specimen_disposal"
