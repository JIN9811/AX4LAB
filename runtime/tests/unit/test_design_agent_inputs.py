"""Ordinary requests must reach installed providers without device access."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from agents.design.agent import DesignAgent
from orchestrator.state import Mode, OrchestratorState
from workspaces.design.catalog import DesignCatalog
from workspaces.design.profiles import Store

MODULE = "metamaterial_unit_cell_designer"


def state_for(source):
    return OrchestratorState(run_id="input-audit", experiment_id="input-audit",
                             mode=Mode.TEST, current_experiment_spec=deepcopy(source))


def context(tmp_path):
    return SimpleNamespace(paths=SimpleNamespace(memory_root=tmp_path))


def test_planning_normalizes_builtin_gyroid_without_rescanning_all_providers(monkeypatch):
    from app.controller import MainController
    from workspaces.design import catalog

    def unexpected_scan():
        pytest.fail("the canonical gyroid name does not require provider discovery")

    monkeypatch.setattr(catalog, "DesignCatalog", unexpected_scan)
    assert MainController._normalize_planning_geometry_type(" Gyroid ") == "gyroid"


def test_legacy_request_size_is_not_replaced_by_manufacturing_maximum():
    agent = DesignAgent()
    state = state_for({"geometry_type": "gyroid", "specimen_size_mm": [20, 25, 30]})
    constraints = agent._resolve_constraints(state)
    pool = agent._candidate_pool(state=state, constraints=constraints, prior_count=0)
    assert {tuple(row["specimen_size_mm"]) for row in pool} == {(20., 25., 30.)}


@pytest.mark.parametrize("size", [[31, 25, 30], [0, 25, 30], [True, 25, 30],
                                 [float("nan"), 25, 30], [20, 25], None])
def test_invalid_or_oversized_requested_size_is_not_silently_clipped(size):
    with pytest.raises(ValueError, match="size|dimension|envelope"):
        DesignAgent()._resolve_constraints(state_for({"geometry_type": "gyroid", "specimen_size_mm": size}))


@pytest.mark.parametrize("geometry", ["bcc", "fcc", "fischer_koch_s", "gyroid", "hexagonal_honeycomb",
    "iwp", "neovius", "octet", "reentrant_honeycomb", "schwarz_d", "schwarz_p", "simple_cubic", "spinodoid", "voronoi"])
def test_ordinary_geometry_fields_route_every_installed_shape_to_shared_request(tmp_path, geometry):
    state = state_for({"geometry_type": geometry, "geometry_parameters": {}, "specimen_size_mm": [20, 25, 30]})
    state.run_metadata["bo_recommended_constraints"] = {"cell_size_mm": 999, "wall_thickness_mm": 999}
    prepared = DesignAgent()._prepare_design_payload(state, context(tmp_path))
    assert prepared["geometry_capability"]
    request = prepared["ranked"][0]["geometry_request"]
    assert request["geometry_id"] == geometry
    assert request["specimen_size_mm"] == [20., 25., 30.]
    assert request["quality"] == "final"
    assert 999 not in request["parameters"].values()


def test_family_parameters_and_representation_survive_ordinary_admission(tmp_path):
    state = state_for({"constraints": {"geometry_type": "gyroid", "representation": "network_positive",
        "geometry_parameters": {"cell_size_mm": 12., "iso_level": 0.1}, "specimen_size_mm": [20, 25, 30]}})
    req = DesignAgent()._prepare_design_payload(state, context(tmp_path))["ranked"][0]["geometry_request"]
    assert req["representation"] == "network_positive"
    assert req["parameters"] == {"cell_size_mm": 12., "iso_level": 0.1}


@pytest.mark.parametrize("source", [
    {"geometry_type": "not_a_shape"},
    {"geometry_type": "voronoi", "geometry_parameters": {"wall_thickness_mm": 1}},
    {"geometry_request": None}, {"design_profile_id": "missing"},
])
def test_invalid_catalog_inputs_do_not_fall_back_to_gyroid(tmp_path, source):
    with pytest.raises(ValueError):
        DesignAgent()._prepare_design_payload(state_for(source), context(tmp_path))


def test_selected_profile_is_resolved_without_copying_jobs_or_mutating_it(tmp_path):
    from workspaces.design.engine import normalize_request
    request = normalize_request({"module_id": MODULE, "geometry_id": "spinodoid", "provider_version": "1.0.0",
        "specimen_size_mm": [20, 25, 30], "seed": 7}, DesignCatalog())
    store = Store(tmp_path / "design_workspace")
    saved = deepcopy(store.data)
    saved["profiles"]["selected"] = {"id": "selected", "name": "Spinodoid", "revision": 2, "request": request}
    store.save(saved)
    state = state_for({"design_profile_id": "selected", "design_profile_revision": 2, "material": "PETG"})
    prepared = DesignAgent()._prepare_design_payload(state, context(tmp_path))
    assert prepared["ranked"][0]["geometry_request"] == request
    assert prepared["constraints"]["material"] == "PETG"
    assert Store(tmp_path / "design_workspace").data == saved
    state.current_experiment_spec["design_profile_revision"] = 1
    with pytest.raises(ValueError, match="revision"):
        DesignAgent()._prepare_design_payload(state, context(tmp_path))


def test_disabled_module_blocks_ordinary_admission(tmp_path):
    store = Store(tmp_path / "design_workspace")
    data = deepcopy(store.data)
    data["modules"][MODULE] = {"enabled": False, "revision": 2}
    store.save(data)
    with pytest.raises(ValueError, match="disabled"):
        DesignAgent()._prepare_design_payload(state_for({"geometry_type": "spinodoid"}), context(tmp_path))


def test_fallback_cannot_replace_requested_dimensions():
    agent = DesignAgent()
    state = state_for({"geometry_type": "gyroid", "specimen_size_mm": [20, 25, 30]})
    constraints = agent._resolve_constraints(state)
    candidate = agent._safe_seed_candidate(state=state, constraints=constraints)
    assert candidate["specimen_size_mm"] == [20, 25, 30]
