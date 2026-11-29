"""Post-hoc comparisons keep the operator's authored structure intact."""
from copy import deepcopy
from pathlib import Path

import pytest

from graphs import review_catalog
from app.inverse_match import compare_proposal


@pytest.fixture(scope="module")
def configs():
    root = Path(review_catalog.__file__).resolve().parent / "configs"
    return {key: graph for key, _, graph in review_catalog.config_items(root, "atr_closed_loop")}


def add(stage):
    return {"op": "add_node", "stage": stage, "purpose": "Use this registered capability."}


def link(source, target, **kwargs):
    return {"op": "connect", "source": source, "target": target,
            "reason": "The result supplies the next operation.", **kwargs}


@pytest.fixture
def printer():
    return {"title": "Prepare a specimen", "actions": [
        add("specimen"), link("idle", "specimen"), link("specimen", "complete"),
    ]}


def test_original_program_survives_exact_and_divergent_comparison(configs, printer):
    original = deepcopy(printer)
    exact = compare_proposal(printer, configs)
    assert exact["status"] == "matched" and exact["graph_id"] == "printer_pipeline"
    assert printer == original

    forced = compare_proposal(printer, configs, reference_id="atr_closed_loop")
    diff, = forced["comparisons"]
    assert forced["status"] == "divergent" and forced["graph_id"] is None
    assert forced["program_digest"] == exact["program_digest"]
    assert ["knowledge", "bo"] in diff["missing_defaults"]
    assert ["specimen", "complete"] in diff["extra_defaults"]
    assert any(e["condition"] == "guardian_decision:stop" for e in diff["retained_conditionals"])
    assert diff["extra_nodes"] == [] and "knowledge" in diff["missing_nodes"]
    assert printer == original


def test_identical_structures_are_ambiguous_and_graph_id_cannot_override(configs, printer):
    source = configs["printer_pipeline"]
    twin = source.model_copy(update={"id": "another_print"})
    duplicate = {source.id: source, twin.id: twin}
    result = compare_proposal(printer, duplicate)
    assert result["status"] == "ambiguous" and result["graph_id"] is None
    assert [c["graph_id"] for c in result["comparisons"]] == sorted(duplicate)
    with pytest.raises(ValueError, match="unavailable"):
        compare_proposal(printer, duplicate, reference_id="foreign")


@pytest.mark.parametrize("action", [add("specimen"), link("idle", "specimen"), link("idle", "complete"),
                                    link("idle", "specimen", when="requested")])
def test_duplicates_or_requested_branch_cannot_be_scored_exact(configs, printer, action):
    printer["actions"].append(action)
    assert compare_proposal(printer, configs, reference_id="printer_pipeline")["status"] == "divergent"


def test_missing_or_out_of_order_itinerary_fails_closed(configs, printer):
    bad_order = dict(printer, actions=printer["actions"][1:] + printer["actions"][:1])
    assert compare_proposal(bad_order, configs, reference_id="printer_pipeline")["status"] == "divergent"
    assert compare_proposal(printer, configs, reference_id="printer_pipeline",
                            itinerary=["idle","complete"])["status"] == "divergent"


def test_default_edges_and_owned_guards_remain_separate(configs):
    graph = configs["atr_closed_loop"]
    program = {"title": "Prior loop with an independent proposal", "actions": [
        *(add(s) for s in ("vision","specimen","equipment","knowledge","analysis","bo","design","manipulation")),
        *(link(s,t) for s,t in [("guardian","design"),("bo","guardian"),("knowledge","bo"),("analysis","knowledge"),
                                ("equipment","analysis"),("vision","equipment"),("manipulation","vision"),
                                ("design","specimen"),("specimen","vision"),("idle","design")])
    ]}
    itinerary = ["idle","design","specimen","vision","equipment","analysis","knowledge","bo","guardian","complete"]
    result = compare_proposal(program, configs, reference_id=graph.id, itinerary=itinerary)
    comp, = result["comparisons"]
    assert result["status"] == "matched"
    assert len(comp["matched_defaults"]) == 10
    assert [e["condition"] for e in comp["itinerary_conditionals"]] == ["guardian_decision:stop"]
    assert comp["retained_conditionals"] != comp["itinerary_conditionals"]
    assert all(e["provenance"] == "installed" for e in comp["retained_conditionals"])
    assert ["guardian","complete"] not in comp["matched_defaults"]


def test_reason_is_sealed_even_when_topology_unchanged(configs, printer):
    a = compare_proposal(printer, configs)
    printer["actions"][-1]["reason"] = "Stop when the specimen has been printed."
    b = compare_proposal(printer, configs)
    assert a["graph_id"] == b["graph_id"]
    assert a["program_digest"] != b["program_digest"]


def test_empty_catalog_and_foreign_ids_are_never_a_match(configs, printer):
    assert compare_proposal(printer, {})["status"] == "divergent"
    with pytest.raises(ValueError, match="ambiguous"):
        compare_proposal(printer, {"alias": configs["printer_pipeline"]})
    with pytest.raises(ValueError, match="itinerary"):
        compare_proposal(printer, configs, itinerary="idle")


def test_condition_selector_is_retained_only_as_installed_evidence(configs, printer):
    comp, = compare_proposal(printer, configs, reference_id="atr_closed_loop")["comparisons"]
    assert any(edge["source"] == "guardian" and edge["default"] and edge["condition"] == "guardian_decision:continue"
               for edge in comp["retained_conditionals"])
    assert any(edge["source"] == "vision" and edge.get("condition_key") == "utm_clear_next_stage"
               and edge.get("condition_value") == "analysis" for edge in comp["retained_conditionals"])
    assert comp["itinerary_conditionals"] == []
