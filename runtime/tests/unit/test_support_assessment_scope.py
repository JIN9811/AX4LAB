"""A planned support assessment is an explicit input for the admitted specimen."""
from copy import deepcopy
import pytest

from app.planning_research_review import reviewed_constraints
from tests.unit.test_design_controller_inputs import controller

FIELD = "support_removal_verified"


@pytest.mark.parametrize("source", ["caller", "agent", "policy", "old_state", "next", "bo", "other_run", "reference"])
def test_design_only_carries_the_current_operator_assessment(tmp_path, monkeypatch, source):
    c = controller(tmp_path)
    spec = {"candidate_id": "id", "specimen_id": "part", "specimen_size_mm": [30] * 3, FIELD: True}
    if source == "reference":
        spec["existing_specimen"] = True
    options = {FIELD: True} if source in ("caller", "next", "other_run", "reference") else {}
    agreed = {"goal": "test", **({FIELD: True} if source == "agent" else {})}
    constraints = reviewed_constraints(options, agreed, {FIELD: True} if source == "policy" else {})
    state = c._state
    run = "old" if source == "other_run" else state.run_id
    state.run_metadata["orchestrator_planning_boundary"] = {
        "key": f"{run}:planning-design:case", "constraints": deepcopy(constraints)}
    if source == "bo":
        constraints[FIELD] = True
    if source == "next":
        state.loop_count = 1
    monkeypatch.setattr(c, "_build_geometry_spec", lambda **kwargs: dict(spec))
    result = c._build_planning_spec(base_spec=spec, constraints=constraints)
    assert result.get(FIELD) is (True if source == "caller" else None)
    assert spec[FIELD] is True


@pytest.mark.parametrize("value", [True, "true", 1, 0, False, None])
def test_operator_assessment_is_literal_and_cannot_be_invented_by_test_defaults(value):
    result = reviewed_constraints({FIELD: value}, {FIELD: True}, {FIELD: True})
    assert result.get(FIELD) is (True if value is True else None)


def test_explicit_assessment_transfers_to_the_selected_first_candidate_only(tmp_path, monkeypatch):
    c = controller(tmp_path)
    state = c._state
    constraints = reviewed_constraints({FIELD: True}, {"goal": "test"}, {})
    state.run_metadata["orchestrator_planning_boundary"] = {
        "key": f"{state.run_id}:planning-design:case", "constraints": deepcopy(constraints)}
    monkeypatch.setattr(c, "_build_geometry_spec", lambda **kwargs: dict(kwargs["base_spec"]))
    def build(part, wall=0.8):
        return c._build_planning_spec(
            base_spec={"specimen_id": part, "candidate_id": part, "wall_thickness_mm": wall}, constraints=constraints)
    assert build("first")[FIELD] is True
    assert build("first")[FIELD] is True
    assert FIELD not in build("replacement")
    assert FIELD not in build("first", wall=0.85)
