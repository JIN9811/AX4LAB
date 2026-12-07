"""Loading work is defined only on the reviewed loading branch and mass basis."""
import hashlib
import struct

import pytest

from experiments.disconnected_lab import sea


def points(rows):
    return [{"displacement_mm": x, "force_N": f} for x, f in rows]


@pytest.mark.parametrize("rows", [
    [(0, 0), (9.9999999999, 200)], [(1, 0), (10, 200)], [(0, 1), (10, 200)],
    [(0, 0), (7, 160), (6, 140), (10, 200)], [(0, 0), (5, 100), (5, 110), (10, 200)],
    [(0, 0), (5, -4), (10, 200)], [(0, 0), (10, float("nan"))], [(0, 0), (float("inf"), 200)],
    [(False, 0), (10, 200)], [(0, 0)],
])
def test_reject_incomplete_or_ambiguous_loading(rows):
    with pytest.raises(ValueError):
        sea.loading_work(points(rows), 10)


def test_interpolated_loading_work_uses_only_approved_interval():
    assert sea.loading_work(points([(0, 0), (4, 80), (12, 240), (15, 220)]), 10) == pytest.approx(1)


def test_approved_catalog_scope_pins_family_and_candidate_bounds():
    from types import SimpleNamespace

    from experiments.disconnected_lab.sea_study import approved_catalog_scope
    from orchestrator.approval_binding import fingerprint
    from workspaces.design.setup_domain import SCHEMA, family_hash

    study = SimpleNamespace(setup_proposal_id="reviewed-setup", candidate_spoke_thickness_mm=[3.0, 4.0, 5.0])
    request = {"module_id": "airless_tire_designer", "geometry_id": "airless_straight",
               "provider_version": "v1", "representation": "solid", "parameters": {"rim_mm": 20}}
    condition = {"family": request, "provider_sha256": "a" * 64}
    domain = {"schema": SCHEMA, "parameter": "spoke_thickness_mm", "unit": "mm", "bounds": [3.0, 5.0],
              "provider_sha256": "a" * 64, "family_sha256": family_hash(request, "spoke_thickness_mm")}

    def scope(run, proposal):
        assert (run, proposal) == ("origin", "reviewed-setup")
        return {"domain": domain, "binding": {"run_id": "origin", "session_id": "session",
                "revisions": {"reviewed-setup": 4}, "space_sha256": fingerprint(domain)}}

    binding = approved_catalog_scope(study, "origin", condition, scope)
    assert binding["session_id"] == "session"
    assert binding["revisions"] == {"reviewed-setup": 4}
    with pytest.raises(ValueError, match="family"):
        approved_catalog_scope(study, "origin", {**condition, "family": {**request, "parameters": {"rim_mm": 21}}}, scope)
    study.candidate_spoke_thickness_mm.append(5.1)
    with pytest.raises(ValueError, match="bounds"):
        approved_catalog_scope(study, "origin", condition, scope)


@pytest.mark.parametrize("override", [
    {"mass_g": 0}, {"mass_g": -1}, {"mass_g": float("nan")}, {"mass_g": True}, {"mass_g": None},
    {"source": "synthetic_cas"}, {"source": "slicer"}, {"method": ""}, {"stl_sha256": "wrong"},
    {"unit": "kg"},
])
def test_fem_mass_must_be_positive_modeled_and_design_specific(override):
    design = {"stl_sha256": "a"*64}
    base = {"source": "modeled_design_mass", "mass_g": 10, "method": "density × volume", "stl_sha256": design["stl_sha256"]}
    with pytest.raises(ValueError):
        sea.modeled_mass({"provenance": {"modeled_mass": {**base, **override}}}, design)


def test_declared_geometry_bounds_must_match_serialized_stl(tmp_path):
    mesh = tmp_path/"actual.stl"
    mesh.write_bytes(bytes(80)+struct.pack("<I12fH", 1, 0, 0, 1, 0, 0, -10, 0, 1, 10, 2, 0, 0, 0))
    sha = hashlib.sha256(mesh.read_bytes()).hexdigest()
    sea.verify_stl_axis(mesh, 2, (-10.0, 10.0), sha)
    with pytest.raises(ValueError):
        sea.verify_stl_axis(mesh, 2, (-14.0, 6.0), sha)


def test_raw_fem_unit_and_digest_fail_closed(tmp_path):
    path = tmp_path/"curve.csv"
    path.write_text("displacement_cm,force_N\n0,0\n1,200\n")
    ref={"path": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    with pytest.raises(ValueError, match="mm"):
        sea.source_curve(tmp_path, ref, "fem")
    path.write_text("displacement_mm,force_N\n0,0\n10,200\n")
    with pytest.raises(ValueError, match="changed"):
        sea.source_curve(tmp_path, ref, "fem")


def test_same_named_legacy_metric_cannot_stand_in_for_reviewed_sea(tmp_path):
    from objectives.compiler import compile_objective
    from objectives.metric_registry import MetricRegistry
    from objectives.schemas import ObjectiveSpec

    spec = ObjectiveSpec(objective_id="sea", version=1, expression={"op": "metric", "metric_id": sea.METRIC})
    registry = MetricRegistry.default()
    legacy = compile_objective(spec, registry)
    with pytest.raises(ValueError, match=r"explicit (?:SEA )?loading axis"):
        sea.reviewed_context(tmp_path, {}, legacy)
    policy = {"method": sea.METHOD, "axis": "x", "strain_interval": [0, 0.5], "geometry_reference": sea.REFERENCE}
    explicit = compile_objective(spec.model_copy(update={"metadata": {"sea_protocol": policy}}), registry)
    assert legacy.objective_hash != explicit.objective_hash
    for change in ({"strain_interval": [0, 0.25]}, {"geometry_reference": "slicer"}, {"mass_source": "legacy"}):
        invalid = compile_objective(spec.model_copy(update={"metadata": {"sea_protocol": {**policy, **change}}}), registry)
        with pytest.raises(ValueError, match="approved SEA protocol"):
            sea.reviewed_context(tmp_path, {}, invalid)


@pytest.mark.parametrize("fault", ["missing", "borrowed", "slicer", "zero", "wrong_cas_receipt", "other_axis", "other_specimen", "other_stl"])
def test_utm_cannot_borrow_or_relabel_evidence(tmp_path, fault):
    from types import SimpleNamespace
    from experiments.disconnected_lab.contracts import digest

    context={"objective_hash": "a"*64}
    plan={"run_id": "run", "specimen_id": "coupon", "design": {"stl_sha256": "1"*64}, "sea": context}
    mass={"kg": 0.0125, "source": "synthetic_cas", "receipt": "receipt"}
    utm={"mass_receipt": "receipt", "sea_context_sha256": digest(context)}
    evidence={**plan, "route_digest": digest(plan), "mass": mass, "utm": utm}
    if fault == "missing": evidence["mass"] = None
    elif fault == "borrowed": mass["source"] = "modeled_design_mass"
    elif fault == "slicer": mass["source"] = "slicer_mass"
    elif fault == "zero": mass["kg"] = 0
    elif fault == "wrong_cas_receipt": utm["mass_receipt"] = "other"
    elif fault == "other_axis": utm["sea_context_sha256"] = "other"
    elif fault == "other_specimen": evidence["specimen_id"] = "other"
    else: evidence["design"] = {"stl_sha256": "2"*64}
    with pytest.raises(ValueError):
        sea.observation(tmp_path, plan, evidence, "utm", SimpleNamespace(objective_hash=context["objective_hash"]))


def test_stl_reference_reader_allocation_is_bounded(tmp_path):
    import tracemalloc
    import numpy
    import json
    from pathlib import Path

    facet=struct.pack("<12fH", 0, 0, 1, 0, 0, -10, 0, 1, 10, 2, 0, 0, 0)
    peaks={}
    for count in (8192, 131072):
        mesh=tmp_path/f"{count}.stl"
        with mesh.open("wb") as stream:
            stream.write(bytes(80)+struct.pack("<I", count))
            for _ in range(count//4096):
                stream.write(facet*4096)
        with mesh.open("rb") as stream:
            checksum=hashlib.file_digest(stream, "sha256").hexdigest()
        tracemalloc.start()
        try:
            sea.verify_stl_axis(mesh, 2, (-10, 10), checksum)
            peaks[count]=tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
    assert peaks[131072] < 1024**2
    assert peaks[131072] - peaks[8192] < 64*1024
    out=Path("/snapshot/.verification")
    if out.is_dir():
        (out/"sea-stl-allocation.json").write_text(json.dumps(peaks))


def test_shared_quadrature_preserves_work_and_reduces_transient_allocation():
    import tracemalloc
    from pathlib import Path
    import json
    from agents.analysis.loading_curve import integrate_loading_work_mj

    curve = points([(i / 1024, i / 16) for i in range(16_384)])
    def prior(points):
        energy = 0.0
        for left, right in zip(points, points[1:], strict=False):
            dx = max(0.0, right["displacement_mm"] - left["displacement_mm"])
            energy += 0.5 * (left["force_N"] + right["force_N"]) * dx
        return max(0.0, energy)

    peaks, values = {}, []
    for fn in (prior, integrate_loading_work_mj):
        tracemalloc.start()
        try:
            values.append(fn(curve))
            peaks[fn.__name__] = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
    assert values[0] == values[1]
    assert peaks["prior"] - peaks["integrate_loading_work_mj"] >= 100_000
    out = Path("/snapshot/.verification")
    if out.is_dir():
        (out/"sea-work-allocation.json").write_text(json.dumps(peaks))


def test_fem_native_loadcase_cannot_contradict_a_copied_sea_label(tmp_path):
    import json
    from experiments.disconnected_lab.contracts import digest
    context = {"axis": "z", "interval_mm": [0, 10], "geometry_reference": sea.REFERENCE, "objective_hash": "a"*64}
    design = {"stl_sha256": "b"*64}
    record = {"curve_asset_uri": "curve.csv", "loadcase": {"axis": "x", "interval_mm": [0, 10],
              "geometry_reference": sea.REFERENCE},
              "provenance": {"sea": context, "sea_context_sha256": digest(context), "source": "synthetic_fem",
              "artifact_sha256": {"curve_asset_uri": "c"*64}, "modeled_mass": {"source": "modeled_design_mass",
              "mass_g": 10, "method": "density-volume fixture", "stl_sha256": design["stl_sha256"]}}}
    path = tmp_path / "result.json"
    path.write_text(json.dumps(record))
    ref = {"record": path.name, "record_sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    with pytest.raises(ValueError, match="loading"):
        sea.fem_inputs(tmp_path, ref, context, design)


def test_legacy_analysis_cannot_publish_under_a_source_bound_objective(tmp_path):
    from types import SimpleNamespace
    from agents.analysis.agent import AnalysisAgent
    from mcp_tools.tool_registry import ToolRegistry
    from objectives.metric_registry import MetricRegistry
    from objectives.service import ObjectiveService
    from objectives.store import ObjectiveStore
    from orchestrator.state import OrchestratorState

    service = ObjectiveService(store=ObjectiveStore(tmp_path/"objectives", run_root=tmp_path/"runs"),
                               registry=MetricRegistry.default())
    protocol = {"method": sea.METHOD, "axis": "z", "strain_interval": [0, 0.5], "geometry_reference": sea.REFERENCE}
    spec = service.create_draft({"objective_id": "reviewed-sea", "version": 1, "expression": {"op": "metric", "metric_id": sea.METRIC},
                                 "metadata": {"sea_protocol": protocol}})
    assert service.validate(spec.objective_id, 1).valid
    service.preview(spec.objective_id, 1, [{"metrics": {sea.METRIC: 0.1}, "fidelity": "synthetic"}])
    service.approve(spec.objective_id, 1, operator="fixture")
    binding = service.activate(spec.objective_id, 1, run_id="run-slicer", operator="fixture")
    state = OrchestratorState(run_id=binding.run_id, experiment_id="fixture-experiment",
                              current_experiment_objective={"objective_hash": binding.objective_hash})
    tools = ToolRegistry()
    tools.register_resource("objective.service", service)
    with pytest.raises(ValueError, match="scoped Run archive.*source-bound SEA"):
        AnalysisAgent()._evaluate_compiled_objective(
            state=state, ctx=SimpleNamespace(tools=tools), uncertainty=0,
            metrics={"specific_energy_absorption_J_per_g": 1/6},
            source_meta={"source": "utm_csv", "path": "legacy-fixture.csv", "fidelity": "measured"}, equipment_result={})
    assert service.store.list_evaluations(run_id=binding.run_id) == []
