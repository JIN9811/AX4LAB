import json

import pytest

from agents.core.orchestrator.experiment_route import InferredRoute
from agents.core.orchestrator.operator_revision import OperatorRevision, operator_revision_request
from backends.llm_backend import LLMResponse
from orchestrator.approval_binding import fingerprint
from tests.unit.test_primary_planning_backend import planning_clients


def example():
    inputs = {"roles": {"entry": "start", "guard": "check", "success": "done", "failure": "abort"},
              "capabilities": {"capture": {"predicates": ["quality:repeat", "quality:complete"],
                                           "evidence_outputs": ["spectrum.v1"], "availability": {}},
                               "fit": {"evidence_inputs": ["spectrum_path"], "predicates": []}},
              "evidence_bindings": {"spectrum.v1": ["spectrum_path"]},
              "knowledge_evidence": {"owner": "knowledge_agent", "sources": [{"source_id": "optics-reference"}]}}
    steps = ["start", "capture", "fit", "check", "done"]
    active = [{"op": "add_node", "stage": stage, "purpose": "Optical " + stage} for stage in ("capture", "fit")]
    for a, b in zip(steps, steps[1:]):
        active.append({"op": "connect", "source": a, "target": b, "reason": a + " completed"})
    plan = InferredRoute.model_validate({"kind": "plan", "language": "en", "summary": "Compare sealed optical coupons.",
        "protocol": {"question": "Signal stability?", "factors": ["wavelength"], "comparison": "Against reference",
                     "endpoints": [{"stage": "capture", "metric": "power", "unit": "mW"}], "sampling": "Fresh spectra",
                     "replicates": 2, "limitations": []},
        "design_basis": {"sampling_mode": "fixed", "initial_observations": "new", "handoffs": []},
        "steps": [{"stage": s, "purpose": s} for s in steps], "graph_edit": {"title": "Optics", "actions": active}})
    return inputs, plan


def revise(changes, *, inputs=None, previous=None, question=None, modify_packet=None, wrong_parent=False):
    supplied, plan = example()
    inputs = inputs if inputs is not None else supplied
    previous = previous or plan
    parent = fingerprint({"rev": 1})
    packet, schema = operator_revision_request("Reconsider observation quality.", inputs, previous, parent, [])
    if modify_packet:
        modify_packet(packet)
    doc = {"kind": "clarify" if question else "revise", "changes": changes}
    if question:
        doc["question"] = question
    response = LLMResponse(model="model", text=json.dumps(doc), raw={"choices": [{"finish_reason": "stop", "message": {}}],
        "ax4lab_delivery": {"provider": "vllm", "endpoint": "local", "model": "model", "response_id": "test-scope"}})
    result = OperatorRevision.from_reply(packet, response, previous=previous, inputs=inputs,
                                         parent_digest="f"*64 if wrong_parent else parent)
    return result, packet, schema


def route(target, when, default, reason):
    return {"target": target, "when": when, "default_route": default, "reason": reason}


def test_edits_choose_outbound_priority_and_bind_evidence_without_touching_other_sources():
    inputs, old = example()
    first = old.model_dump(exclude_none=True)
    changes = [{"op": "outbound", "source": "capture", "routes": [
                    route("capture", "quality:repeat", False, "Reacquire missing signal"),
                    route("fit", None, True, "capture completed")]},
               {"op": "handoffs", "drop": [], "add": [{"producer": "capture", "artifact": "spectrum.v1",
                                                           "consumer": "fit", "use": "same_trial"}]},
               {"op": "itinerary", "steps": [0, 1, {"stage": "capture", "purpose": "Second observation"}, 2, 3, 4]}]
    revised, packet, _ = revise(changes)
    actions = revised.candidate.graph_edit.actions
    assert [(a.target, a.when) for a in actions if getattr(a, "source", None) == "capture"] == [
        ("capture", "quality:repeat"), ("fit", None)]
    assert revised.action_changes == ["retained", "retained", "retained", "added", "revised", "retained", "retained"]
    assert revised.removed_action_count == 0 and revised.operations == changes
    assert old.model_dump(exclude_none=True) == first == packet["previous"]
    assert revised.base_digest == fingerprint(first) and revised.candidate.protocol == old.protocol
    assert revised.candidate.steps[2].purpose == "Second observation"
    assert revised.candidate.design_basis.handoffs[0].consumer == "fit"
    assert packet["knowledge_evidence"] == inputs["knowledge_evidence"]
    assert not {"catalog", "reference_graph", "expected_edges", "response_schema"} & packet.keys()


def test_unchanged_edge_reuses_original_implicit_default_encoding():
    original = example()[1]
    edits = [{"op": "summary", "text": "New scope."},
             {"op": "outbound", "source": "capture", "routes": [route("fit", None, True, "capture completed")]}]
    result, _, _ = revise(edits)
    assert result.candidate.graph_edit == original.graph_edit
    assert result.action_changes == ["retained"] * len(original.graph_edit.actions)


@pytest.mark.parametrize("changes", [
    [{"op": "summary", "text": "Compare sealed optical coupons."}],
    [{"op": "summary", "text": "A"}, {"op": "summary", "text": "B"}],
    [{"op": "itinerary", "steps": [0, 1, 2, 7]}],
    [{"op": "itinerary", "steps": [0, 1, 1, 4]}],
    [{"op": "outbound", "source": "fit", "routes": [route("done", "quality:repeat", False, "x")]}],
    [{"op": "outbound", "source": "capture", "routes": [route("unregistered", None, True, "x")]}],
    [{"op": "outbound", "source": "capture", "routes": [route("fit", None, True, "x"),
                                                              route("fit", "quality:complete", True, "y")]}],
    [{"op": "handoffs", "drop": [], "add": [{"producer": "fit", "artifact": "spectrum.v1",
                                                  "consumer": "capture", "use": "same_trial"}]}],
    [{"op": "sampling_basis", "sampling_mode": "fixed", "initial_observations": "available_rows"}],
    [{"op": "protocol", "field": "replicates", "value": True}],
    [{"op": "authorize", "device": "reader"}],
])
def test_invalid_noop_or_unpublished_edits_fail_closed(changes):
    with pytest.raises(ValueError):
        revise(changes)


def test_clarification_is_agent_authored_and_bound_to_one_exact_parent():
    c, _, _ = revise([], question="Which signal-to-noise threshold?")
    assert c.candidate.kind == "clarify" and c.candidate.summary == "Which signal-to-noise threshold?"
    assert c.action_changes == [] and not c.candidate.graph_edit
    with pytest.raises(ValueError):
        revise([], question="Which threshold?", wrong_parent=True)
    with pytest.raises(ValueError):
        revise([{"op": "summary", "text": "tampered"}],
               modify_packet=lambda p: p["previous"].update(summary="foreign state"))


def test_registered_software_operation_is_reviewable_without_an_equipment_readiness_claim():
    inputs, plan = example()
    inputs["capabilities"]["fit"]["operations"] = ["estimate_peak"]
    result, _, _ = revise([{"op": "itinerary", "steps": [0, 1, {"stage": "fit", "operation": "estimate_peak",
                                                "purpose": "Estimate a peak on the recorded spectrum."}, 3, 4]}], inputs=inputs)
    assert result.candidate.steps[2].operation == "estimate_peak"
    assert not result.candidate.equipment_bindings
    with pytest.raises(ValueError):
        revise([{"op": "itinerary", "steps": [0, {"stage": "fit", "operation": "move_stage", "purpose": "Move it"}, 4]}],
               inputs=inputs, previous=plan)


def test_each_removed_connection_is_attributed_to_its_original_source():
    result, _, _ = revise([{"op": "outbound", "source": "capture", "routes": [route("check", None, True, "Inspect directly.")]},
                           {"op": "outbound", "source": "fit", "routes": []}])
    assert result.removed_by_source == {"capture": 1, "fit": 1}
    assert result.removed_action_count == 2
    assert result.action_changes.count("added") == 1


@pytest.mark.parametrize("provider", ["openai", "vllm"])
@pytest.mark.asyncio
async def test_explicit_operator_revision_alone_gets_2048_on_the_pinned_provider(planning_clients, provider):
    from agents.base_agent import primary_planning_backend
    from backends.prompt_registry import PlanningPurpose, get_system_prompt

    inputs, previous = example()
    _, grammar = operator_revision_request("Change the protocol.", inputs, previous, "a" * 64, [])
    ctx, calls, _ = planning_clients
    purpose = PlanningPurpose.OPERATOR_REVISION
    with primary_planning_backend(provider):
        await ctx.complete("orchestrator_plan", json.dumps({"operation": "revise_experiment_graph"}),
                           owner="orchestrator_agent", planning_purpose=purpose, inverse_route_schema=grammar)
        with pytest.raises(ValueError):
            await ctx.complete("orchestrator_plan", "x", owner="orchestrator_agent", planning_purpose=purpose)
    body = calls[0][2]
    assert [call[0] for call in calls] == [provider]
    assert body.get("max_tokens", body.get("max_completion_tokens")) == 2048
    assert body["messages"][0]["content"] == get_system_prompt("orchestrator_plan", planning_purpose=purpose)
    if provider == "vllm":
        assert body["response_format"]["json_schema"]["schema"] == grammar.schema


def test_canonical_prior_restores_only_nullable_fields_and_preserves_its_exact_seal():
    from agents.core.orchestrator.operator_revision import restore_effective_plan

    _, previous = example()
    full = previous.model_dump()
    full["protocol"]["replicates"] = None
    full["protocol"]["endpoints"][0]["stage"] = None
    prior = InferredRoute.model_validate(full)
    saved = prior.model_dump(exclude_none=True)
    sealed = fingerprint(saved)
    with pytest.raises(ValueError):
        InferredRoute.model_validate(saved)
    assert restore_effective_plan(saved) == prior
    assert fingerprint(saved) == sealed == fingerprint(restore_effective_plan(saved).model_dump(exclude_none=True))
    assert "stage" not in saved["protocol"]["endpoints"][0] and "replicates" not in saved["protocol"]
    saved["protocol"]["endpoints"][0].pop("unit")
    with pytest.raises(ValueError):
        restore_effective_plan(saved)


def test_summary_edit_of_uncertain_replication_does_not_invent_stage_or_replicates():
    inputs, previous = example()
    full = previous.model_dump()
    full["protocol"]["replicates"] = None
    full["protocol"]["endpoints"][0]["stage"] = None
    prior = InferredRoute.model_validate(full)
    result, packet, _ = revise([{"op": "summary", "text": "Revised optical question."}], previous=prior, inputs=inputs)
    assert result.candidate.protocol == prior.protocol
    assert packet["base"]["effective_digest"] == fingerprint(prior.model_dump(exclude_none=True))
    assert "replicates" not in packet["previous"]["protocol"]
    with pytest.raises(ValueError):
        revise([{"op": "protocol", "field": "endpoints", "value": [{"unit": "mW", "metric": "power"}]}],
               previous=prior, inputs=inputs)
