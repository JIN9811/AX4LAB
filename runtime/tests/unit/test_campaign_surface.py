"""Fixed manufacturing coordinates are part of the experiment, including warm start."""
from types import SimpleNamespace

import pytest

from agents.bo.agent import BOAgent
from agents.design.agent import DesignAgent
from app.controller import MainController
from learning.bo_parameter_space import BOParameterSpace
from orchestrator.state import Mode, OrchestratorState


def new_campaign(tmp_path):
    c = MainController.__new__(MainController)
    c._state = OrchestratorState(run_id="campaign", experiment_id="trial", mode=Mode.TEST,
                                current_experiment_spec={"bottom_cap_enabled": True, "skin_thickness_mm": .8})
    c._paths = SimpleNamespace(memory_root=tmp_path)
    c._planning_session_id = "session"
    return c


def add_earlier_measurements(state, *, bottom):
    space = {**BOAgent.DEFAULT_PARAMETER_SPACE, "bottom_cap_enabled": [bottom],
             "skin_thickness_mm": [.8 if bottom else 0.]}
    points = BOParameterSpace.from_mapping(space).lhs_points(8, seed=7)
    for index, point in enumerate(points[:7]):
        state.experiment_evaluations.append({
            "evaluation_id": f"prior-{index}", "candidate_id": f"prior-{index}", "source": "analysis_agent",
            "simulated": True, "fidelity": "synthetic", "objective_score": .1 + index / 100,
            "metrics": {**point, "specific_energy_absorption_J_per_g": .1 + index / 100},
            "objective": {"metric_name": "specific_energy_absorption_J_per_g", "constraints": point},
        })
    return points


@pytest.mark.parametrize("prior_bottom", [False, True])
def test_test_route_resolves_cap_policy_before_comparing_measurements(tmp_path, prior_bottom):
    c = new_campaign(tmp_path)
    state = c._state
    points = add_earlier_measurements(state, bottom=prior_bottom)
    base = {"geometry_type": "gyroid", "test_mode_autofill": True,
            "skin_thickness_mm": .8, "bottom_cap_enabled": True}
    plan = c._publish_orchestrator_design_contract(base, cycle_index=1, total_cycles=3)
    assert plan["bottom_cap_enabled"] is False and plan["skin_thickness_mm"] == 0.
    initial = state.run_metadata["bo_initial_design"]
    assert initial["parameter_space"]["bottom_cap_enabled"] == [False]
    assert initial["parameter_space"]["skin_thickness_mm"] == [0.]
    assert initial["index"] == (1 if prior_bottom else 8)
    assert initial["constraints"]["wall_thickness_mm"] == points[initial["index"] - 1]["wall_thickness_mm"]
    effective = DesignAgent()._resolve_constraints(state)
    assert effective["skin_thickness_mm"] == 0. and not effective["bottom_cap_enabled"]


def test_real_profile_preserves_the_requested_cap_and_ignores_the_last_candidate(tmp_path):
    c = new_campaign(tmp_path)
    state = c._state
    state.mode = Mode.LIVE
    state.current_experiment_spec = {"bottom_cap_enabled": False, "skin_thickness_mm": 0., "tpms_thickness": .64}
    base = {"geometry_type": "gyroid", "skin_thickness_mm": .8, "bottom_cap_enabled": True,
            "cell_size_bounds_mm": [5, 10], "wall_thickness_bounds_mm": [.6, 1.2]}
    plan = c._publish_orchestrator_design_contract(base, cycle_index=1, total_cycles=3)
    initial = state.run_metadata["bo_initial_design"]
    assert initial["parameter_space"]["bottom_cap_enabled"] == [True]
    assert initial["parameter_space"]["skin_thickness_mm"] == [.8]
    assert initial["parameter_space"]["tpms_thickness"] == [0.]
    effective = DesignAgent()._resolve_constraints(state)
    assert effective["bottom_cap_enabled"] and effective["skin_thickness_mm"] == plan["skin_thickness_mm"] == .8


@pytest.mark.parametrize("choice", [None, True, False])
def test_cleanup_is_never_invented_or_overridden_by_model_or_runtime_policy(choice, tmp_path):
    from app.planning_research_review import reviewed_constraints

    explicit = {} if choice is None else {"boundary_cleanup": choice}
    claims = {"boundary_cleanup": not choice}
    assert reviewed_constraints(explicit, claims, claims).get("boundary_cleanup") is choice
    modified = MainController._normalize_test_mode_constraints(explicit, claims)
    assert modified.get("boundary_cleanup") is choice


@pytest.mark.parametrize("count", [1, 3])
def test_initial_sampling_and_all_test_publications_use_the_same_fixed_coordinates(tmp_path, count):
    c = new_campaign(tmp_path)
    base = {"geometry_type": "gyroid", "test_mode_autofill": True,
            "skin_thickness_mm": .8, "bottom_cap_enabled": True}
    planned = c._publish_orchestrator_design_contract(base, cycle_index=1, total_cycles=count)
    state = c._state
    state.run_metadata["bo_recommended_constraints"].update(skin_thickness_mm=.8, bottom_cap_enabled=True)
    effective = c._design_constraints_for_cycle(planned)
    published = c._apply_test_cycle_surface_cap_policy(effective, cycle_index=1)
    for key in ("bottom_cap_enabled", "skin_thickness_mm"):
        assert effective[key] == published[key] == state.run_metadata["bo_initial_design"]["constraints"][key]
