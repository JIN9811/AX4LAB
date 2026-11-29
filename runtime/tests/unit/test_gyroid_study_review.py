"""The historical specimen and mass source must survive selection into native graph review."""
from pathlib import Path

import pytest

from app import route_authoring as route

ROOT = Path(__file__).resolve().parents[2]
STUDY_ID = "E-INSPECT-CAMPAIGN-001"
METRIC = "specific_energy_absorption_j_per_g"


def protocol(**endpoint_changes):
    return route.ExperimentProtocol.model_validate({
        "question": "How does Gyroid geometry affect SEA?", "factors": ["cell size", "wall thickness"],
        "comparison": "One specimen per proposed geometry", "sampling": "collect a full compression curve",
        "replicates": None, "limitations": [],
        "endpoints": [{"metric": METRIC, "unit": "J/g", "stage": "analysis", **endpoint_changes}],
    })


def stages():
    return [{"stage": stage, "owner": stage + "_agent", "operation": None}
            for stage in ("design", "specimen", "vision", "equipment", "analysis", "knowledge", "bo", "guardian")]


def ordinary():
    return {"owner_reports": {}, "metric_protocols": {METRIC: {"method": "other_cas_method",
            "unit": "J/g", "owner": "analysis_agent", "source_owners": ["equipment_agent"],
            "requires": ["specimen_mass", "compression_curve"], "requires_objective_parameters": True}}}


def test_reference_is_opt_in_and_does_not_change_default_measurement():
    assert "study_id" in route.Proposal.model_fields
    from app.gyroid_study import references
    refs = references(ROOT)
    base = ordinary()
    with_catalog = {**base, "study_references": refs}
    assert route.environment_digest(base) == route.environment_digest(with_catalog)
    assert route.environment_digest(base) != route.environment_digest(with_catalog, STUDY_ID)
    review, holds = route.review_protocol(protocol(), stages(), with_catalog)
    assert review["endpoints"][0]["method"] == "other_cas_method"
    assert holds


def test_selected_study_preserves_scope_and_review_evidence():
    from app.gyroid_study import references, validate_setup
    ref = references(ROOT)[STUDY_ID]
    validate_setup(ref, {"geometry_type": "gyroid", "cell_size_bounds_mm": [6, 9],
                         "wall_thickness_bounds_mm": [0.6, 0.9], "specimen_size_mm": [30, 30, 30]})
    review, holds = route.review_protocol(protocol(), stages(), ordinary(), study_reference=ref)
    result = review["endpoints"][0]
    assert result["binding"] == "registered_study_protocol"
    assert result["requires"] == ["slicer_plate_mass", "compression_curve"]
    assert result["parameters"]["compression_window_mm"] == [0, 15]
    assert result["parameters"]["mass_source"] == "slicer"
    assert result["parameters"]["mass_unit"] == "g"
    assert result["method"] == "slicer_mass_loading_work_50pct.v1"
    assert any("replicate" in item.lower() for item in holds)


@pytest.mark.parametrize("changes", [{"mass_source": "cas"}, {"specimen_size_mm": [31, 30, 30]},
    {"cell_size_bounds_mm": [7, 9]}, {"wall_thickness_bounds_mm": [0.6, 1.0]},
    {"geometry_type": "spoke"}, {"objective_direction": "minimize"},
    {"geometry_request": {"specimen_size_mm": [10, 10, 10]}}])
def test_selected_reference_rejects_conflicting_setup(changes):
    from app.gyroid_study import references, validate_setup
    with pytest.raises(ValueError):
        validate_setup(references(ROOT)[STUDY_ID], changes)


@pytest.mark.parametrize("change", [{"unit": "MJ/m3"}, {"metric": "compressive_strength_mpa"},
    {"stage": "equipment"}, {"method": "cas_loading"}, {"operation": "cas.mass"}])
def test_conflicting_metric_stage_unit_or_method_cannot_validate_study(change):
    from app.gyroid_study import references
    with pytest.raises(ValueError):
        route.review_protocol(protocol(**change), stages(), ordinary(), study_reference=references(ROOT)[STUDY_ID])


def test_cas_objective_cannot_be_overridden_by_historical_reference():
    from app.gyroid_study import references
    context = ordinary()
    context["objective"] = {"metrics": [{"metric": METRIC, "unit": "J/g", "protocol": {"method": "other_cas_method"}}]}
    with pytest.raises(ValueError):
        route.review_protocol(protocol(), stages(), context, study_reference=references(ROOT)[STUDY_ID])


def test_missing_slicer_or_curve_owner_cannot_validate_study():
    from app.gyroid_study import references
    for missing in ("specimen","equipment"):
        selected = [step for step in stages() if step["stage"] != missing]
        with pytest.raises(ValueError):
            route.review_protocol(protocol(), selected, ordinary(), study_reference=references(ROOT)[STUDY_ID])


@pytest.mark.parametrize("change", ["bypass_bo", "bypass_design", "wrong_order", "wrong_owner", "duplicate_analysis"])
def test_the_mass_normalized_endpoint_requires_one_complete_optimization_pass(change):
    from app.gyroid_study import references
    selected = stages()
    if change.startswith("bypass_"):
        selected = [s for s in selected if s["stage"] != change.removeprefix("bypass_")]
    elif change == "wrong_order":
        selected[4], selected[6] = selected[6], selected[4]
    elif change == "wrong_owner":
        selected[4]["owner"] = "vision_agent"
    else:
        selected.append(selected[4])
    with pytest.raises(ValueError):
        route.review_protocol(protocol(), selected, ordinary(), study_reference=references(ROOT)[STUDY_ID])


def test_exact_graph_bytes_version_and_registered_document_are_required(tmp_path):
    from types import SimpleNamespace
    from app.gyroid_study import references, selected_reference
    app_root = tmp_path / "app"
    app_root.mkdir()
    asset = ROOT / "app" / "gyroid_unit_cell_50pct.json"
    copied = app_root / asset.name
    copied.write_bytes(asset.read_bytes())
    context = {"study_references": references(tmp_path)}
    installed = SimpleNamespace(id="atr_closed_loop", version="0.2.0")
    for graph in (SimpleNamespace(id="utm_test_flow", version="0.2.0"), SimpleNamespace(id="atr_closed_loop", version="0.2.1")):
        with pytest.raises(ValueError):
            selected_reference(context, STUDY_ID, graph, tmp_path, {})
    with pytest.raises(ValueError):
        selected_reference(context, "unknown", installed, tmp_path, {})
    graph_file = tmp_path / "graphs" / "configs" / "atr_closed_loop.yaml"
    graph_file.parent.mkdir(parents=True)
    graph_file.write_text("graph: {id: atr_closed_loop, name: overwritten}")
    with pytest.raises(ValueError):
        selected_reference(context, STUDY_ID, installed, tmp_path, {})
    copied.write_bytes(asset.read_bytes().replace(b'"slicer"', b'"scales"'))
    assert references(tmp_path) == {}
    with pytest.raises(ValueError):
        selected_reference({"study_references": references(tmp_path)}, STUDY_ID, installed, tmp_path, {})


def test_old_method_name_remains_the_default_and_unknown_explicit_methods_hold():
    review, holds = route.review_protocol(protocol(method="unregistered_method"), stages(), ordinary())
    assert review["endpoints"][0]["binding"] == "unverified" and holds
