from copy import deepcopy

from langgraph.graph import END, START, StateGraph
import pytest

from agents.core.orchestrator.experiment_route import InferredRoute
from graphs.agent_route_preview import compile_agent_route
from orchestrator.approval_binding import fingerprint


ROLES = {"entry": "start", "guard": "review", "success": "done", "failure": "failed"}
SCOPE = {"roles": ROLES, "capabilities": {"collect": {"operations": ["weigh"]}, "revise": {"operations": []},
                                         "unused": {"operations": []}}}


def add(stage):
    return {"op": "add_node", "stage": stage, "purpose": f"Review capability {stage}"}


def connect(source, target, *, branch=False):
    return {"op": "connect", "source": source, "target": target, "reason": f"Handoff from {source} to {target}",
            **({"when": "requested"} if branch else {})}


def step(stage):
    return {"stage": stage, "purpose": f"Inspect {stage}", **({"operation": "weigh"} if stage == "collect" else {})}


@pytest.fixture
def proposal():
    return {"kind": "plan", "language": "en", "summary": "Repeat a mass check if its review requests it.",
            "steps": [step(stage) for stage in ["start", "collect", "review", "revise", "collect", "review", "done"]],
            "protocol": {"question": "What is the specimen mass?", "factors": [], "comparison": "Replicate masses",
                         "endpoints": [{"metric": "mass", "unit": "g", "stage": "collect", "operation": "weigh"}],
                         "sampling": "Report the stable mass.", "replicates": None, "limitations": []},
            "graph_edit": {"title": "Review a mass measurement",
                           "actions": [add("collect"), add("revise"), connect("start", "collect"),
                                       connect("collect", "review"), connect("review", "done"),
                                       connect("review", "revise", branch=True), connect("revise", "collect")]}}


def compile_proposal(proposal, inputs=SCOPE):
    return compile_agent_route(InferredRoute.model_validate(proposal), inputs)


def test_actual_stategraph_exactly_preserves_the_authored_cycle_without_an_installed_route(proposal, monkeypatch):
    real_compile = StateGraph.compile
    compiled = []

    def capture(self, *args, **kwargs):
        result = real_compile(self, *args, **kwargs)
        compiled.append(result)
        return result

    monkeypatch.setattr(StateGraph, "compile", capture)
    preview = compile_proposal(proposal)
    graph, = compiled
    projected = graph.get_graph()
    expected = [(a["source"], a["target"]) for a in proposal["graph_edit"]["actions"] if a["op"] == "connect"]
    assert {(e.source, e.target) for e in projected.edges} == {*expected, (START, "start"), ("done", END)}
    assert set(projected.nodes) == {START, END, "start", "collect", "review", "revise", "done"}
    assert [(e["source"], e["target"]) for e in preview["edges"]] == expected
    assert preview["edges"][-2]["when"] == "requested"
    assert [n["role"] for n in preview["nodes"]].count("capability") == 2
    assert preview["itinerary"] == [s["stage"] for s in proposal["steps"]]
    assert preview["program_digest"] == fingerprint(proposal["graph_edit"])
    assert preview["compiler"] == "langgraph.StateGraph"
    assert preview["execution_enabled"] is False
    with pytest.raises(RuntimeError, match="no execution handlers"):
        graph.invoke({"inspected": True})


def test_reason_identity_is_separate_from_topology_and_removed_branches(proposal):
    full = compile_proposal(proposal)
    edited = deepcopy(proposal)
    edited["graph_edit"]["actions"][-1]["reason"] = "Repeat under the reviewed condition"
    explained = compile_proposal(edited)
    assert full["topology_digest"] == explained["topology_digest"]
    assert full["program_digest"] != explained["program_digest"]
    edited["graph_edit"]["actions"] = [a for a in edited["graph_edit"]["actions"] if "revise" not in
                                      (a.get("stage"), a.get("source"), a.get("target"))]
    edited["steps"] = [step(stage) for stage in ["start", "collect", "review", "done"]]
    direct = compile_proposal(edited)
    assert direct["topology_digest"] != full["topology_digest"]
    assert {n["id"] for n in direct["nodes"]} == {"start", "collect", "review", "done"}


def test_explicit_conditional_completion_never_acquires_an_invented_default(proposal):
    actions = proposal["graph_edit"]["actions"]
    for action in actions:
        if action.get("target") == "done":
            action["when"] = "requested"
    actions.append(connect("review", "failed", branch=True))
    preview = compile_proposal(proposal)
    from_guard = [edge for edge in preview["edges"] if edge["source"] == "review"]
    assert [edge["target"] for edge in from_guard] == ["done", "revise", "failed"]
    assert all(edge["when"] == "requested" for edge in from_guard)
    assert {node["role"] for node in preview["nodes"]} == {"entry", "capability", "guard", "success", "failure"}


@pytest.mark.parametrize(("mutate", "error"), [
    (lambda p: p["graph_edit"]["actions"].append(add("other")), "Unknown capability"),
    (lambda p: p["graph_edit"]["actions"].append(add("collect")), "repeated node"),
    (lambda p: p["graph_edit"]["actions"].append(connect("review", "start", branch=True)), "entry"),
    (lambda p: p["graph_edit"]["actions"].append(connect("done", "failed")), "terminal"),
    (lambda p: p["graph_edit"]["actions"].append(connect("collect", "revise")), "default"),
    (lambda p: p["graph_edit"]["actions"].append(connect("review", "revise", branch=True)), "Repeated connection"),
    (lambda p: p["graph_edit"]["actions"].append(connect("review", "done", branch=True)), "Repeated connection"),
    (lambda p: p["graph_edit"]["actions"].append(connect("collect", "done", branch=True)), "bypasses"),
    (lambda p: p["graph_edit"]["actions"].insert(0, connect("start", "collect")), "before"),
    (lambda p: p["graph_edit"]["actions"].append(add("unused")), "unreachable"),
    (lambda p: p["graph_edit"]["actions"].pop(), "no path to a terminal"),
    (lambda p: p["steps"].pop(1), "itinerary"),
    (lambda p: p["steps"][1].update(operation="open_valve"), "Unregistered operation"),
    (lambda p: p["protocol"]["endpoints"][0].update(stage="unused"), "measurement stage"),
])
def test_malformed_or_unowned_proposal_is_rejected(proposal, mutate, error):
    mutate(proposal)
    with pytest.raises(ValueError, match=error):
        compile_proposal(proposal)
