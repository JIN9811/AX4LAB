"""A bounded synthetic airless-tire study executable from its reviewed route."""
from hashlib import sha256
import json
import re

from langgraph.graph import StateGraph, START, END

from experiments.airless_rehearsal_sources import design, fixture_value, observe_fem, observe_utm, worker_spec
from experiments.benchmark import run_benchmark
from experiments.multi_fidelity_strategy import STRATEGY
from tools.repository_layout.sandbox import require_boundary

NODES = ["fem", "utm", "select", "sample", "recommend"]


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def review_plan(controller):
    snapshot = controller._setup_store().snapshot()
    goal = next((b for b in snapshot["blocks"] if b["topic_key"] == "research.goal"), {})
    text = (goal.get("confirmed_values") or {}).get("research.goal", "")
    if goal.get("agreement_status") != "confirmed":
        raise ValueError("Confirm the research goal in Experimental Setup first")
    match = re.fullmatch(r"maximize airless tire compression strength to at least (\d+(?:\.\d+)?) MPa[.]?",text,re.I)
    if not match or not 0 < float(match[1]) < 10000:
        raise ValueError("Use the rehearsal goal: Maximize airless tire compression strength to at least <value> MPa")
    run_id = controller._state.run_id or "offline-"+digest(controller._planning_session_id)[:16]
    return dict(version="airless-rehearsal.v2", strategy=STRATEGY, seed=17, run_id=run_id, operation_id="offline-airless-compression-v1",
                session_id=controller._planning_session_id, setup_revision=snapshot["revision"],
                goal=text, target_mpa=float(match[1]), target_source="utm", objective="maximize compressive_strength_mpa",
                setup=dict(material="TPU 68D", loadcase={"mode":"radial_compression","strain_limit":.20},
                           geometry="airless_straight", parameter="spoke_thickness_mm", widths_mm=[1.,1.5,2.,2.5,3.],
                           worker=worker_spec(), anchor_index=0, initial_index=4,
                           costs={"fem":1,"utm":2,"fabrication":3}, budget=11, adaptive_actions=1,
                           budget_unit="synthetic cost units", prior="paired synthetic anchor, sunk cost"),
                route=dict(version="1", nodes=list(NODES), edges=[list(e) for e in zip([START,*NODES],[*NODES,END])]))


def run_graph(plan):
    require_boundary()
    setup = plan["setup"]
    costs = setup["costs"]
    widths = setup["widths_mm"]
    initial = setup["initial_index"]
    anchor = setup["anchor_index"]
    def decide(state):
        condition = digest([setup["geometry"], setup["material"], setup["loadcase"]])
        observations = [
            {"width_mm": widths[i], "source": source, "strength_mpa": value,
             "condition_id": condition, "provenance": f"synthetic_{source}"}
            for i, source, value in state["rows"]
        ]
        response = run_benchmark({"strategies": [plan["strategy"]], "multi_fidelity_study": {
            "widths_mm": widths, "condition_id": condition, "costs": costs,
            "remaining_budget": setup["budget"] - state["used_budget"], "observations": observations}})
        if not response["ok"]:
            raise ValueError(response["failure"]["message"])
        return response["strategies"][plan["strategy"]]
    def fem(state):
        record = observe_fem(plan, initial)
        value = record["metrics"]["compressive_strength_mpa"]
        return {**state,"evidence":{"fem":record},"rows":[*state["rows"],(initial,"fem",value)],
                "used_budget":costs["fem"]}
    def utm(state):
        record, dispatch = observe_utm(plan, initial)
        return {**state,"evidence":{**state["evidence"],"utm":record},"dispatch":dispatch,
                "rows":[*state["rows"],(initial,"utm",record["eng_stress_mpa"][0])],
                "used_budget":state["used_budget"]+costs["utm"]+costs["fabrication"]}
    def select(state):
        return {**state,"selection":decide(state)}
    def sample(state):
        action = state["selection"]["next"]
        if max(v for _,s,v in state["rows"] if s=="utm") >= plan["target_mpa"] or not action:
            return state
        index, source = action["index"], action["source"]
        if source == "fem":
            record = observe_fem(plan,index)
            value = record["metrics"]["compressive_strength_mpa"]
            capture = None
        else:
            record,capture = observe_utm(plan,index)
            value = record["eng_stress_mpa"][0]
        return {**state,"rows":[*state["rows"],(index,source,value)],"adaptive_observation":record,
                "adaptive_dispatch":capture,"used_budget":state["used_budget"]+action["cost"]}
    def recommend(state):
        decision = decide(state)
        target_met = max(v for _,s,v in state["rows"] if s=="utm") >= plan["target_mpa"]
        reason = "observed_target" if target_met else (
            "adaptive_action_limit" if "adaptive_observation" in state else "budget")
        decision.update(next=None, stop=reason)
        return {**state, "decision":decision, "recommended_design":design(plan,decision["recommendation"]),
                "stop_reason":reason}
    handlers = dict(fem=fem,utm=utm,select=select,sample=sample,recommend=recommend)
    builder = StateGraph(dict)
    for node in plan["route"]["nodes"]:
        def visit(state, handler=handlers[node], name=node):
            return {**handler(state),"trace":[*state["trace"],name]}
        builder.add_node(node,visit)
    for a,b in plan["route"]["edges"]:
        builder.add_edge(a,b)
    prior = [(anchor,s,fixture_value(anchor,s,plan["seed"])) for s in ("fem","utm")]
    return builder.compile().invoke(dict(trace=[],rows=prior,used_budget=0))
