"""Positive control for representation and review; the injected answer is never a model-quality score."""
from copy import deepcopy
import json
import os
from pathlib import Path
import pytest

from app import inverse_route
from orchestrator.approval_binding import fingerprint
from tests.unit.test_inverse_live import GRAPH, REQUESTS, live_route, pending, proposal, reopen


def test_sealed_scope_keeps_its_original_input_contract(monkeypatch):
    old = {"capabilities": {"test": {"outputs": ["curve"], "availability": {"read": {"status": "ready"}}}},
           "roles": {}, "studies": {}}
    current = deepcopy(old)
    current["capabilities"]["test"].update(evidence_inputs=["geometry"], evidence_outputs=["curve"],
                                          predicates=["quality:held"])
    monkeypatch.setattr(inverse_route, "_grounded_inputs", lambda *a: (current, {}))
    def sealed(scope, version=None):
        owner = {"operator_request": "test", "inputs_digest": fingerprint(scope)}
        if version is not None:
            owner["input_contract_version"] = version
        return {"inverse_design": owner, "planning_brief": {"initial_request": "test"}, "knowledge_evidence": {}}

    inverse_route.verify_scope(None, sealed(old), {}, {})
    active = sealed(current, 2)
    inverse_route.verify_scope(None, active, {}, {})
    current["capabilities"]["test"]["predicates"].append("quality:pass")
    with pytest.raises(ValueError):
        inverse_route.verify_scope(None, active, {}, {})
    current["capabilities"]["test"]["availability"]["read"]["status"] = "blocked"
    with pytest.raises(ValueError):
        inverse_route.verify_scope(None, sealed(old), {}, {})
    with pytest.raises(ValueError):
        inverse_route.verify_scope(None, sealed(current, 999), {}, {})


@pytest.mark.asyncio
@pytest.mark.usefixtures("handoff_no_external")
@pytest.mark.parametrize("omit_guard", [False, True])
async def test_review_never_fills_missing_owner_branch(monkeypatch, tmp_path, omit_guard):
    answer = proposal("gyroid")
    async with live_route(monkeypatch, tmp_path, lambda _: answer) as live:
        # Obtain the positive control on the TEST side. Only the recorded response sees its topology.
        native = (await live.client.get("/api/graphs/" + GRAPH)).json()["graph"]
        actions = [a for a in answer["graph_edit"]["actions"] if a["op"] == "add_node"]
        for edge in native["edges"]:
            meta = edge["metadata"]
            if meta.get("runtime_edge") != "logical_transition":
                continue
            key = meta.get("condition_key")
            predicate = (f"{key}:{meta['condition_value']}" if key else
                         meta.get("condition") or meta.get("transition_condition") or edge.get("condition"))
            if omit_guard and predicate == "guardian_decision:error":
                continue
            action = {"op": "connect", "source": meta["from_stage"], "target": meta["to_stage"],
                      "reason": "Recorded positive control for a published decision.", "default_route": meta["default_transition"]}
            if predicate not in (None, "always", "default"):
                action["when"] = predicate
            actions.append(action)
        answer["graph_edit"]["actions"] = actions
        record = pending(await live.post(REQUESTS["gyroid"]))["request"]
        draft = record["draft"]
        design = draft["inverse_design"]
        assert design["author_agent"] == "orchestrator_agent"
        assert len(live.packets) == 1 and "previous_agent_design" not in live.packets[0]
        assert design["provider_json_digest"] == fingerprint(answer)
        assert design["input_contract_version"] == 2
        assert design["status"] == ("divergent" if omit_guard else "matched")
        assert draft["authored_graph"]["execution_enabled"] is False
        assert "reviewed_digest" not in record and draft["protocol_holds"]
        assert draft["protocol"]["endpoints"][0]["unit"] == "J/g"
        reopen(monkeypatch, live.controller, live.session)
        response = await live.editor(draft["digest"])
        assert response.status_code == 200, response.text
        review = response.json()
        assert review["actions"] == actions
        assert len(review["authored_graph"]["edges"]) == (19 if omit_guard else 20)
        assert review["review_contract"]["graph_id"] == GRAPH
        output = os.getenv("AX4LAB_ROUTE_CAPTURE")
        if output:
            name = "missing-predicate" if omit_guard else "exact-predicates"
            witness = {"source": "Positive/negative control at recorded model boundary; not inference.",
                       "model_response": answer, "review_status": design["status"],
                       "logical_contract": design["comparisons"][0]["logical_contract"],
                       "stage_count": len(draft["authored_graph"]["nodes"]),
                       "review_digest": draft["digest"], "after_restore": review["draft_digest"],
                       "execution_enabled": draft["authored_graph"]["execution_enabled"],
                       "owner": design["author_agent"]}
            Path(output).with_name(name + "-fixture.json").write_text(
                json.dumps(witness, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
