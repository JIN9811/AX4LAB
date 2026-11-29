from copy import deepcopy
from pathlib import Path

import pytest
from pydantic import ValidationError

from agents.core.orchestrator.experiment_route import InferredRoute
from app.inverse_match import compare_proposal
from graphs import review_catalog
from graphs.agent_edits import Connect, materialize
from graphs.agent_route_preview import compile_agent_route
from tests.unit.test_agent_route_preview import SCOPE, proposal


def _guarded(proposal):
    plan = deepcopy(proposal)
    choices = [row for row in plan["graph_edit"]["actions"] if row.get("source") == "review"]
    for row in choices:
        row["when"] = "inspection:accept" if row["target"] == "done" else "inspection:retry"
        row["default_route"] = row["target"] == "revise"
    scope = deepcopy(SCOPE)
    scope["capabilities"]["review"] = {"predicates": ["inspection:retry", "inspection:accept", "inspection:reject"]}
    return plan, scope


def test_two_independent_predicates_may_reach_same_target(proposal):
    plan, scope = _guarded(proposal)
    plan["graph_edit"]["actions"].append({"op": "connect", "source": "review", "target": "revise",
                                         "when": "inspection:reject", "reason": "Revise rejected evidence."})
    preview = compile_agent_route(InferredRoute.model_validate(plan), scope)
    assert preview["execution_enabled"] is False
    assert [(e["when"], e.get("default_route", False)) for e in preview["edges"]
            if e["source"] == "review" and e["target"] == "revise"] == [("inspection:retry", True),
                                                                         ("inspection:reject", False)]


def test_multitarget_or_foreign_signal_is_rejected(proposal):
    plan, scope = _guarded(proposal)
    actions = plan["graph_edit"]["actions"]
    options = [a for a in actions if a.get("source") == "review"]
    options[1]["when"] = options[0]["when"]
    with pytest.raises(ValueError, match="predicate"):
        compile_agent_route(InferredRoute.model_validate(plan), scope)
    options[1]["when"] = "another:reject"
    with pytest.raises(ValueError, match="predicate"):
        compile_agent_route(InferredRoute.model_validate(plan), scope)


@pytest.mark.parametrize("when,default", [(None, False), ("requested", True), ("bad=>code", False)])
def test_malformed_routing_selectors_rejected(when, default):
    with pytest.raises(ValidationError):
        Connect(op="connect", source="x", target="y", reason="A result is ready", when=when, default_route=default)


@pytest.fixture()
def comparison_control():
    configs = {key: graph for key, _, graph in review_catalog.config_items(
        Path(review_catalog.__file__).resolve().parent / "configs", "atr_closed_loop")}
    graph = configs["atr_closed_loop"]
    fixed_roles = {"idle", "guardian", "complete", "error"}
    actions = [{"op": "add_node", "stage": s, "purpose": "Review capability."}
               for s in sorted(set(graph.stage_dispatch) - fixed_roles)]
    # This post-hoc positive control exercises coverage only. No reference row is ever author input.
    for source in graph.stage_dispatch:
        for row in graph.transition_candidates(source):
            meta = row["metadata"]
            key = meta.get("condition_key")
            predicate = f"{key}:{meta['condition_value']}" if key else row["condition"]
            action = {"op": "connect", "source": source, "target": row["to_stage"], "reason": "Compare the control."}
            if predicate != "default":
                action.update(when=predicate, default_route=row["default"])
            actions.append(action)
    program = {"title": "Comparison control", "actions": actions}
    return configs, graph, program


def test_provider_must_author_each_registered_logical_transition(comparison_control):
    configs, graph, program = comparison_control
    actions = program["actions"]
    actual, = compare_proposal(program, configs, reference_id=graph.id)["comparisons"]
    assert actual["exact"] and actual["logical_contract"]["exact"]
    assert actual["logical_contract"]["matched"] == actual["logical_contract"]["expected"] == 20
    victim = next(a for a in actions if a.get("when") == "guardian_decision:stop")
    victim["when"] = "requested"
    actual, = compare_proposal(program, configs, reference_id=graph.id)["comparisons"]
    assert not actual["exact"] and not actual["logical_contract"]["exact"]
    assert actual["logical_contract"]["matched"] == 19
    with pytest.raises(ValueError, match="review"):
        materialize(graph, program, agent_names=(), module_ids=(), catalog=configs)


def test_overlapping_matches_obey_original_branch_precedence(comparison_control):
    configs, graph, program = comparison_control
    actions = program["actions"]
    def authored_index(predicate):
        return next(i for i, a in enumerate(actions) if a.get("source") == "vision" and a.get("when") == predicate)

    first, second = authored_index("utm_clear_next_stage:analysis"), authored_index("next_stage:manipulation")
    actions[first], actions[second] = actions[second], actions[first]
    ctx = {"utm_clear_next_stage": "analysis", "next_stage": "manipulation"}
    assert graph.next_stage("vision", state_metadata=ctx) == "analysis"
    reordered = graph.model_copy(deep=True)
    choices = graph.transition_candidates("vision")
    first = next(row["index"] for row in choices if row["metadata"].get("condition_value") == "analysis")
    second = next(row["index"] for row in choices if row["condition"] == "next_stage:manipulation")
    reordered.edges[first], reordered.edges[second] = reordered.edges[second], reordered.edges[first]
    assert reordered.next_stage("vision", state_metadata=ctx) == "manipulation"
    result = compare_proposal(program, configs, reference_id=graph.id, require_predicates=True)
    row, = result["comparisons"]
    assert row["logical_contract"]["exact"] and row["logical_contract"]["matched"] == 20
    assert result["status"] == "divergent" and row["branch_precedence"]["status"] == "changed"
    assert row["branch_precedence"]["source"] == "vision"
