"""Domain discovery, shared projections and compatibility with pinned Design receipts."""

import json
import shutil
from copy import deepcopy
from pathlib import Path

import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient

from objectives.metric_registry import MetricRegistry
from workspaces.design.agent_inputs import catalog_input_fields
from workspaces.design.api import create_router
from workspaces.design.catalog import DEFAULT_ROOT, DesignCatalog
from workspaces.design.domains import SCHEMA, DomainRegistry, domain_for_spec
from workspaces.design.engine import normalize_request, request_sha256
from workspaces.design.service import DesignService
from workspaces.design.setup_domain import SCHEMA as SETUP_SCHEMA
from workspaces.design.setup_domain import edit_context, reviewed_domain

CELL = "metamaterial_unit_cell_designer"
TIRE = "airless_tire_designer"


@pytest.fixture(scope="module")
def registry():
    return DomainRegistry()


def test_packages_reference_only_installed_providers_and_analysis_metrics(registry):
    assert not registry.errors
    packages = registry.packages()
    assert {p["module_id"] for p in packages} >= {CELL, TIRE}
    metrics = MetricRegistry.default()
    for package in packages:
        assert package["schema"] == SCHEMA
        assert package["package_sha256"] == request_sha256(
            {k: v for k, v in package.items() if k != "package_sha256"}
        )
        owner = package["module_id"]
        assert {r["geometry_id"] for r in package["geometry_providers"]} == {
            g for m, g in registry.catalog.geometries if m == owner
        }
        for ref in package["geometry_providers"]:
            record = registry.catalog.geometries[owner, ref["geometry_id"]]
            assert record["source_fingerprint"] == ref["source_fingerprint"]
            assert ref["provider_version"] == record["version"]
            assert ref["representations"] == record["descriptor"]["representations"]
        for item in package["objectives"]:
            metric = metrics.get(item["metric_id"])
            assert (item["unit"], item["label"]) == (metric.unit, metric.label)
    packages[0]["objectives"].clear()
    assert registry.packages()[0]["objectives"]


@pytest.mark.parametrize(
    "module,geometry,axis", [(CELL, "gyroid", "z"), (TIRE, "airless_straight", "y")]
)
def test_live_and_virtual_projections_share_the_api_contract(
    tmp_path, registry, module, geometry, axis
):
    service = DesignService(tmp_path / "memory", tmp_path / "artifacts", catalog=registry.catalog)
    app = FastAPI()
    app.include_router(create_router(service))
    try:
        with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 1)) as client:
            base = f"/api/design/modules/{module}"
            response = client.get("/api/design/domains")
            assert response.json() == {"domains": registry.packages(), "errors": []}
            assert str(DEFAULT_ROOT) not in response.text
            assert client.get(base + "/domain").json() == registry.package(module)
            assert client.get("/api/design/modules/missing/domain").status_code == 404
            modules = client.get("/api/design/modules").json()["modules"]
            assert next(m for m in modules if m["id"] == module)[
                "domain_package"
            ] == registry.reference(module)
            contract = client.get(f"{base}/geometries/{geometry}/contract").json()
            request = contract["request_template"]
            validated = client.post("/api/design/validate", json={"request": request}).json()
            assert validated["request"] == request
            assert "domain_package" not in request
            assert validated["request_sha256"] == request_sha256(request)
            package = validated["domain_package"]
            assert (
                package
                == contract["domain_package"]
                == domain_for_spec({"geometry_request": request}, catalog=registry.catalog)
            )
            assert package["simulation"]["loading_axis"] == axis
            assert package["simulation"]["solvers"] == []
            solvers = {s["id"]: s for s in package["simulation"]["planned_solvers"]}
            assert all(
                s["status"] == "planned" and s["supported"] is False for s in solvers.values()
            )
            assert solvers["voxel_elastic"]["scope"] == "elastic_only"
            assert solvers["virtual_compression"]["scope"] == "full_range"
            assert "uncalibrated surrogate" in solvers["virtual_compression"]["label"]
            assert package["units"]["force"] == "N" and package["units"]["displacement"] == "mm"
            assert package["manufacturing"]["process"] == "FDM"
            assert package["knowledge"]["research_sources"] == contract["research_sources"]
            assert [f["key"] for f in package["variables"]] == validated["active_parameter_keys"]
            assert (
                client.get(
                    "/api/design/domains", headers={"origin": "https://bad.test"}
                ).status_code
                == 403
            )
    finally:
        service.shutdown()


def test_design_fields_honor_representation_roles_and_visible_when(registry):
    spec = {"geometry_type": "gyroid", "representation": "network_positive"}
    fields = registry.for_spec(spec)["variables"]
    assert [(f["key"], f["unit"]) for f in fields] == [("cell_size_mm", "mm"), ("iso_level", "")]
    request = {
        "module_id": TIRE,
        "geometry_id": "airless_straight",
        "provider_version": "1.0.0",
        "parameters": {"placement_mode": "cell_size", "inner_ring": False},
    }
    before = deepcopy(request)
    keys = [f["key"] for f in registry.for_spec(request)["variables"]]
    assert "circumferential_cell_size_mm" in keys and "spoke_count" not in keys
    assert "inner_ring_thickness_mm" not in keys
    assert request == before
    for change in (
        {"provider_version": "2.0.0"},
        {"module_id": CELL},
        {"geometry_id": "missing"},
        {"representation": "unknown"},
    ):
        assert not registry.for_spec(dict(request, **change))
    assert not registry.for_spec({"geometry_type": "gyroid", "geometry_request": None})


def _install(root: Path, module_id: str):
    target = root / module_id
    target.mkdir(parents=True)
    for name in ("module.yaml", "provider.py", "icon.svg", "domain.yaml"):
        shutil.copy(DEFAULT_ROOT / CELL / name, target / name)
    for name, identity in (("module.yaml", module_id), ("domain.yaml", module_id + "_domain")):
        path = target / name
        original = yaml.safe_load(path.read_text())
        path.write_text(json.dumps(dict(original, id=identity)))
    source = Path("geometries/simple_cubic")
    shutil.copytree(DEFAULT_ROOT / CELL / source, target / source)
    return target / "domain.yaml"


def test_extension_registration_and_metadata_refresh_preserve_numerical_identity(tmp_path):
    root = tmp_path / "modules"
    path = _install(root, "extension")
    service = DesignService(
        tmp_path / "memory", tmp_path / "artifacts", catalog=DesignCatalog(root)
    )
    try:
        req = {"module_id": "extension", "geometry_id": "simple_cubic", "provider_version": "1.0.0"}
        before = service.validate(req)
        assert before["domain_package"]["id"] == "extension_domain"
        path.write_text(json.dumps(dict(json.loads(path.read_text()), label="New display label")))
        assert service.refresh()["errors"] == []
        after = service.validate(req)
        assert (
            before["domain_package"]["package_sha256"] != after["domain_package"]["package_sha256"]
        )
        assert after["domain_package"]["label"] == "New display label"
        assert before["request_sha256"] == after["request_sha256"]
        assert before["source_fingerprint"] == after["source_fingerprint"]
        path.unlink()
        assert service.refresh()["errors"] == []
        assert service.validate(req)["domain_package"] == {}
    finally:
        service.shutdown()


@pytest.mark.parametrize(
    "bad",
    [
        {"objectives": ["unknown"]},
        {"objectives": ["peak_force_n", "peak_force_n"]},
        {"simulation": {"loading_axis": "radial", "planned_solvers": []}},
        {"simulation": {"loading_axis": "y", "planned_solvers": ["invented"]}},
        {"command": "run"},
        {"label": "https://bad.test/icon"},
        {"axes": {"x": "Length"}},
    ],
)
def test_invalid_optional_metadata_is_isolated_and_discovery_never_runs_code(tmp_path, bad):
    path = _install(tmp_path, "extension")
    path.write_text(json.dumps(dict(json.loads(path.read_text()), **bad)))
    _install(tmp_path, "valid")
    (tmp_path / "valid/geometries/simple_cubic/provider.py").write_text("raise AssertionError()")
    registry = DomainRegistry(DesignCatalog(tmp_path))
    assert [error["module"] for error in registry.errors] == ["extension"]
    assert [p["module_id"] for p in registry.packages()] == ["valid"]
    assert ("extension", "simple_cubic") in registry.catalog.geometries
    assert not registry.for_spec({"geometry_type": "simple_cubic"})  # ambiguous
    assert registry.for_spec({"module_id": "valid", "geometry_id": "simple_cubic"})


def test_duplicate_domain_ids_and_outside_metadata_do_not_bind(tmp_path):
    path = _install(tmp_path, "one")
    other = _install(tmp_path, "two")
    shutil.copy(path, other)
    registry = DomainRegistry(DesignCatalog(tmp_path))
    assert not registry.packages() and len(registry.errors) == 2
    other.unlink()
    other.symlink_to(path)
    registry = DomainRegistry(DesignCatalog(tmp_path))
    assert registry.package("one") and not registry.package("two")
    assert [error["module"] for error in registry.errors] == ["two"]


def test_setup_context_and_planning_share_domain_without_changing_archived_space(
    tmp_path, registry
):
    fields = catalog_input_fields(catalog=registry.catalog)
    variant = next(
        v for v in fields["geometry_parameters"]["variants"] if v["geometry_id"] == "simple_cubic"
    )
    request = normalize_request(
        {k: variant[k] for k in ("module_id", "geometry_id", "provider_version")}, registry.catalog
    )
    service = DesignService(tmp_path, tmp_path / "artifacts", catalog=registry.catalog)
    try:
        profile = service.create_profile({"request": request, "name": "Cubic"})
        context = edit_context(profile["id"], tmp_path)
        assert context["domain_package"] == variant["domain_package"] == registry.reference(CELL)
        draft = {
            "schema": SETUP_SCHEMA,
            "design_profile_id": profile["id"],
            "design_profile_revision": 1,
            "parameter": "strut_diameter_mm",
            "bounds": [1.2, 1.5],
        }
        approved = reviewed_domain(draft, tmp_path)
        assert "domain_package" not in approved
        assert approved["provider_sha256"] == registry.for_spec(request)["source_fingerprint"]
        assert approved == reviewed_domain(approved, tmp_path)
        with pytest.raises(ValueError):
            reviewed_domain(dict(approved, domain_package={"id": "forged"}), tmp_path)
    finally:
        service.shutdown()
