"""Link explicit cleanup, actual campaign STL output, planning export and geometry receipts."""
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from agents.design.agent import DesignAgent
from app.control.geometry import PlanningGeometry
from mcp_tools.mock_tools import _generate_geometry_stl
from orchestrator.state import Mode, OrchestratorState
from workspaces.design.catalog import DesignCatalog
from workspaces.design.campaign import _campaign_request, campaign_stl_export


def campaign(**changes):
    params = dict(run_id="gyroid-run", experiment_id="gyroid-exp", candidate_id="candidate",
                  specimen_id="coupon", geometry_type="gyroid", gyroid_parameterization="wall_cell_v1",
                  specimen_size_mm=[30., 30., 30.], wall_thickness_mm=1.2, cell_size_mm=10.,
                  skin_thickness_mm=.8, bottom_cap_enabled=True, top_cap_enabled=False, tpms_resolution=72)
    return {**params, **changes}


def digest(p):
    with p.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def test_campaign_respects_the_frozen_cleanup_choice_and_legacy_omission():
    catalog = DesignCatalog()
    strict = _campaign_request(campaign(), catalog)
    assert "boundary_cleanup" not in strict
    assert _campaign_request(campaign(boundary_cleanup=False), catalog) == strict
    assert _campaign_request(campaign(boundary_cleanup=True), catalog) == {**strict, "boundary_cleanup": True}
    for invalid in ("true", 1, 0, None):
        with pytest.raises(ValueError, match="boundary_cleanup"):
            _campaign_request(campaign(boundary_cleanup=invalid), catalog)


@pytest.mark.parametrize("enabled", [False, True])
def test_design_preserves_the_requested_policy_when_its_candidate_changes(enabled):
    state = OrchestratorState(run_id="trial", experiment_id="exp", mode=Mode.TEST,
                              current_experiment_spec={"constraints": {"boundary_cleanup": enabled}})
    state.run_metadata["bo_recommended_constraints"] = {
        "wall_thickness_mm": .8, "cell_size_mm": 8., "boundary_cleanup": not enabled}
    assert DesignAgent()._resolve_constraints(state)["boundary_cleanup"] is enabled


def test_production_gyroid_preserves_both_meshes_and_binds_measures_to_final(tmp_path, monkeypatch):
    spec = campaign(boundary_cleanup=True)
    source = tmp_path / "generated"
    data = _generate_geometry_stl(dict(spec, output_dir=str(source)))
    receipt = data["geometry_receipt"]
    final = Path(data["stl_path"])
    raw = Path(data["original_stl_path"])
    assert final.parent == raw.parent == source
    assert receipt["artifacts"]["original_stl"]["sha256"] == digest(raw)
    assert receipt["artifacts"]["stl"]["sha256"] == digest(final) != digest(raw)
    assert receipt["checks"]["ok"] and receipt["checks"]["disconnected_components"] == 1
    assert not check_geometry_alarms(receipt)
    cleanup = receipt["provider_metadata"]["boundary_cleanup"]
    assert cleanup["removed_components"] == 1 and 0 < cleanup["removed_volume_fraction"] <= .001
    report = data["geometry_report"]
    assert data["estimated_volume_mm3"] == report["estimated_volume_mm3"] == round(receipt["volume_mm3"], 3)
    assert report["connected_component_count_after_cleanup"] == 1
    assert report["serialized_mesh_cleanup"]["final_validation"]["ok"]
    owner = PlanningGeometry()
    owner._state = SimpleNamespace(run_id=spec["run_id"], experiment_id=spec["experiment_id"])
    root = tmp_path / spec["run_id"]
    exported = root / "planning" / spec["specimen_id"]
    owner._write_planning_files(exported, spec, dict(data, design_workspace_receipt=receipt))
    info = json.loads((exported / "experiment_spec.json").read_bytes())["design_workspace_export"]
    assert info["stl_sha256"] == digest(exported / "specimen.stl") == digest(final)
    assert info["original_stl_sha256"] == digest(exported / raw.name) == digest(raw)
    assert info["boundary_cleanup"] == cleanup
    with pytest.raises(ValueError, match="receipt"):
        campaign_stl_export(final, dict(spec, boundary_cleanup=False), receipt)

    def no_second_mesh(*a, **kw):
        pytest.fail("A validated campaign mesh should never be recomputed in Specimen.")

    monkeypatch.setattr("workspaces.design.engine.generate_geometry", no_second_mesh)
    token = digest(exported / "campaign_receipt.json")
    target = root / "specimens" / spec["specimen_id"]
    bound = dict(spec, campaign_receipt_sha256=token, output_dir=str(target))
    assert info["campaign_receipt_sha256"] == token
    result = _generate_geometry_stl(bound)
    assert result["geometry_receipt"] == receipt
    assert result["geometry_report"]["campaign_receipt_sha256"] == token
    assert digest(target / "specimen.stl") == digest(final)
    assert digest(target / raw.name) == digest(raw)
    for changes in ({"candidate_id": "other"}, {"experiment_id": "other"}, {"wall_thickness_mm": 1.0},
                    {"campaign_receipt_sha256": "0" * 64}, {"specimen_id": "other"}, {"boundary_cleanup": False},
                    {"output_dir": str(root / "planning" / spec["specimen_id"])}):
        with pytest.raises(ValueError):
            _generate_geometry_stl({**bound, **changes})
    # Viewing a previous candidate cannot republish it, change timestamps,
    # or treat an edited specification as the approved geometry.
    records = {p: p.stat().st_mtime_ns for p in exported.iterdir()}
    ticket = dict(spec, campaign_receipt_sha256=token)
    assert owner._write_planning_files(exported, ticket, None) == {"campaign_receipt_sha256": token}
    assert records == {p: p.stat().st_mtime_ns for p in exported.iterdir()}
    archive = exported / "experiment_spec.json"
    before = archive.read_bytes()
    archive.write_text(json.dumps({**json.loads(before), "wall_thickness_mm": 1.0}))
    with pytest.raises(ValueError):
        _generate_geometry_stl(bound)
    archive.write_bytes(before)
    approved = exported / "specimen.stl"
    approved.unlink()
    approved.symlink_to(final)
    with pytest.raises(ValueError):
        _generate_geometry_stl(bound)
    approved.unlink()
    approved.write_bytes(b"changed")
    with pytest.raises(ValueError):
        _generate_geometry_stl(bound)
    assert digest(target / "specimen.stl") == digest(final)
    raw.write_bytes(b"changed")
    with pytest.raises(ValueError, match="original STL"):
        campaign_stl_export(final, spec, receipt)

@pytest.mark.parametrize("policy", [{}, {"boundary_cleanup": True}, {"boundary_cleanup": False}])
def test_controller_keeps_cleanup_in_the_plan_and_out_of_bo_recommendations(policy, tmp_path):
    from app.controller import MainController

    owner = MainController.__new__(MainController)
    owner._state = OrchestratorState(run_id="trial", experiment_id="exp", mode=Mode.TEST)
    owner._state.run_metadata["bo_recommended_constraints"] = {
        "cell_size_mm": 8., "wall_thickness_mm": .8, "boundary_cleanup": not policy.get("boundary_cleanup", False)}
    base = dict(campaign(), **policy)
    next_inputs = owner._design_constraints_for_cycle(base)
    assert next_inputs["cell_size_mm"] == 8.
    assert next_inputs.get("boundary_cleanup") is policy.get("boundary_cleanup")
    owner._paths = SimpleNamespace(memory_root=tmp_path)
    owner._validated_printer_defaults = lambda **_: dict(
        printer_model="Bambu Lab X2D", printer_profile="x2d", slicer_profile_hint="0.2mm_quality",
        layer_height_mm=.2, nozzle_diameter_mm=.4, storage="ftps")
    spec = owner._build_geometry_spec(base_spec=campaign(), constraints=next_inputs)
    assert spec.get("boundary_cleanup") is policy.get("boundary_cleanup")


@pytest.mark.parametrize("fault", ["", "candidate", "params", "previous", "run", "contract", "unready"])
def test_controller_test_campaign_reuses_only_its_own_final_candidate(fault):
    from workspaces.design.campaign import selected_campaign

    state = OrchestratorState(run_id="r", experiment_id="e", mode=Mode.LIVE)
    point = {"cell_size_mm": 8., "wall_thickness_mm": .8}
    ref = "design-r-c001"
    contract = dict(schema="orchestrator_design_contract.v1", contract_id=ref, status="ready",
                    requested_parameters=dict(point), mode="test", cycle_index=1)
    state.run_metadata["orchestrator_design_contract"] = contract
    spec = dict(campaign(), **point, requested_parameters=dict(point), orchestrator_design_contract_ref=ref)
    if fault == "candidate":
        spec["cell_size_mm"] = 9.
    if fault == "params":
        spec["requested_parameters"]["wall_thickness_mm"] = 1.
    if fault == "previous":
        state.loop_count += 1
    if fault == "run":
        state.run_id = "other"
    if fault == "contract":
        spec["orchestrator_design_contract_ref"] = ""
    if fault == "unready":
        contract["status"] = "blocked"
    assert selected_campaign(state, spec, SimpleNamespace(paths=object())) is (not fault)


def check_geometry_alarms(receipt):
    from policies.guardian_gate import guardian_gate

    state = OrchestratorState(run_id="trial", experiment_id="exp", mode=Mode.TEST)
    result = guardian_gate(state=state, stage="specimen", phase="post",
                           payload={"geometry_receipt": receipt})
    return result["alarms"]


def cleanup_receipt():
    raw, final = "a" * 64, "b" * 64
    original = dict(ok=False, stl_sha256=raw, watertight=True, disconnected_components=3,
                    reject_reasons=["disconnected_components"])
    cleanup = dict(status="removed", policy="tiny_boundary_fragments_v1", max_removed_volume_fraction=.001,
                   removed_components=2, removed_volume_fraction=.00001)
    return dict(schema="ax4lab.geometry_receipt.v1", ok=True, quality="final", final_geometry_valid=True,
                request={"boundary_cleanup": True, "quality": "final"},
                provider_metadata=dict(legacy={"serialized_mesh_cleanup": {"final_validation": original}},
                                       boundary_cleanup=cleanup),
                artifacts={"original_stl": {"sha256": raw}, "stl": {"sha256": final}},
                checks=dict(ok=True, watertight=True, stl_sha256=final, disconnected_components=1,
                            stl_reload="passed", within_envelope=True, provider_validation={"ok": True}, reject_reasons=[]))


def test_original_component_check_after_verified_cleanup_is_history_only():
    receipt = cleanup_receipt()
    assert not check_geometry_alarms(receipt)
    raw = receipt["provider_metadata"]["legacy"]["serialized_mesh_cleanup"]["final_validation"]
    assert raw["ok"] is False
    raw["blocks_workflow"] = True
    assert any(a["severity"] == "blocking" for a in check_geometry_alarms(receipt))


@pytest.mark.parametrize(("field", "value"), [
    ("checks.ok", False), ("checks.provider_validation.ok", False), ("checks.disconnected_components", 2),
    ("artifacts.original_stl.sha256", "c" * 64), ("checks.stl_sha256", "c" * 64),
    ("provider_metadata.boundary_cleanup.removed_volume_fraction", .5),
    ("provider_metadata.boundary_cleanup.removed_components", 1),
    ("request.boundary_cleanup", False), ("provider_metadata.legacy.serialized_mesh_cleanup.final_validation.reject_reasons",
                                        ["disconnected_components", "degenerate_faces"])])
def test_incomplete_or_contradictory_cleanup_keeps_the_original_alarm(field, value):
    receipt = cleanup_receipt()
    part = receipt
    *parents, name = field.split(".")
    for key in parents:
        part = part[key]
    part[name] = value
    assert any(a["source_path"].endswith("serialized_mesh_cleanup.final_validation")
               for a in check_geometry_alarms(receipt))
