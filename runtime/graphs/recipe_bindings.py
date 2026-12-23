"""Bind a subset of installed owner contracts ONLY to offline rehearsal functions."""
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict

from agents.analysis.compression_rehearsal import measure
from agents.core.orchestrator.capabilities import OwnerCatalog
from graphs.schema import load_graph_config
from orchestrator.approval_binding import fingerprint, graph_config_digest


@dataclass(frozen=True)
class Operation:
    stage: str
    requires: str
    produces: str
    workspace: str
    action: str


OPERATIONS = {
    "lab_perception": Operation("vision", "specimen", "target", "/device-bridge/vision-utm", "Check pickup camera and detection"),
    "specimen_transfer": Operation("manipulation", "target", "transfer", "/lerobot", "Check calibration and policy"),
    "placement_verification": Operation("vision", "transfer", "placement", "/device-bridge/vision-utm", "Verify platen placement"),
    "utm_compression_cycle": Operation("equipment", "placement", "curve", "/equipment/windows", "Check instrument, worker, skills and RAW export"),
    "utm_measurement_analysis": Operation("analysis", "curve", "measurement", "/ide", "Check loading interval and units"),
    "guardian_decision": Operation("guardian", "measurement", "review", "/ide", "Review the route and request separate approval"),
}
# The input determines which contracts have to be satisfied by previous steps.
START = {"analysis": "curve", "compression": "placement", "transfer": "specimen"}

# Only these steps consume a specific sub-phase rather than the stage itself.
HANDOFFS = {
    "specimen_transfer": ("specimen_placement",
                          {"specimen_result", "observation.pickup_target"},
                          {"robot_task_result.v1", "post_place_interlock"}),
    "placement_verification": ("verify_placement",
                               {"post_place_interlock", "rollout_stop"},
                               {"vision_manipulation_completion"}),
    "utm_compression_cycle": ("compression_after_transfer",
                              {"experiment_spec", "verified_specimen_utm_handoff", "vision_manipulation_completion"},
                              {"utm_data_ready.v1", "utm_csv_path"}),
}


def _phase(name, module):
    if name not in HANDOFFS:
        return {}
    key, inputs, outputs = HANDOFFS[name]
    io = module.get("io_contract")
    phases = io.get("phase_contracts") if isinstance(io, dict) else None
    phase = phases.get(key) if isinstance(phases, dict) else None
    if not isinstance(phase, dict) or phase.get("operation") != name:
        return None
    for label, required in (("requires", inputs), ("produces", outputs)):
        actual = phase.get(label)
        if (not isinstance(actual, list) or not all(isinstance(x, str) for x in actual)
                or sorted(actual) != sorted(required)):
            return None
    return {key: phase}


def operations(route):
    result, current = [], START[route]
    while current != "review":
        matches = [name for name, spec in OPERATIONS.items() if spec.requires == current]
        if len(matches) != 1 or matches[0] in result:
            raise ValueError("Ambiguous or cyclic rehearsal contract")
        result.append(matches[0])
        current = OPERATIONS[matches[0]].produces
    return result


def _equipment(owner):
    """Return only aggregate metadata. No worker connection, saved identity or paths."""
    from app.route_equipment import skill_references
    from app.research_measurements import compression_binding
    from utils.equipment_profiles import DEFAULT_UTM_PROFILE_ID, EquipmentProfileRegistry

    try:
        registry = EquipmentProfileRegistry.default(memory_root=owner._deps.paths.memory_root)
        profile = registry.get(registry.selected_id)
        catalog = skill_references(owner)
        count = sum(row["target_profile"] == profile.profile_id for row in catalog["skills"])
        try:
            valid = compression_binding(owner, owner._state.mode.value)["binding"] == profile.profile_id
        except ValueError:
            valid = False
        adapter = profile.equipment_module or ("utm" if profile.profile_id == DEFAULT_UTM_PROFILE_ID else "generic")
        return dict(adapter=adapter, deployed_skills=count, complete=catalog["complete"], measurement_contract=valid)
    except (ValueError, KeyError, OSError):
        return dict(adapter="unknown", deployed_skills=0, complete=False, measurement_contract=False)


def installation(owner=None):
    """Discover code descriptors and their current graph bindings. Never construct device agents."""
    from agents.core.guardian.module import CORE_MODULE
    from agents.module_discovery import discover_agent_modules

    if owner is None:
        root = Path(__file__).resolve().parent
        graph = load_graph_config(root / "configs/atr_closed_loop.yaml")
        modules = discover_agent_modules()
        registry, reports, active = None, {}, None
    else:
        from app.route_authoring import scoped_reports
        root = owner._active_graph_module_root()
        graph = owner._active_graph_config()
        registry = owner._deps.agent_registry
        modules = registry.modules()
        active = set(registry.active_names())
        reports = scoped_reports(owner, active)

    descriptors = {m.agent_name: m.describe() for m in (*modules, CORE_MODULE)}
    bindings = {}
    if graph is not None:
        rows, declarations = OwnerCatalog(registry, graph, graph_root=root).resolve_with_modules()
        nodes = {node.id: node for node in graph.nodes}
        for name, op in OPERATIONS.items():
            candidates = [r for r in rows if r["stage"] == op.stage and r["role"] == "stage_dispatch"]
            if len(candidates) != 1:
                continue
            row = candidates[0]
            agent = row["owner"]
            descriptor = descriptors.get(agent)
            module = declarations[row["node_id"]]
            phase = _phase(name, module)
            if (not descriptor or active is not None and agent not in active
                    or phase is None or module.get("id") != descriptor["id"]
                    or module.get("handler") != row["handler"]
                    or nodes[row["node_id"]].handler not in (None, "", row["handler"])
                    or module.get("orchestration_contract") != row["contract"]
                    or graph.stage_dispatch.get(op.stage) != row["node_id"]
                    or row["module_id"] != "modules/" + descriptor["id"]
                    or row["handler"] != descriptor["handler"]
                    or name not in descriptor.get("capabilities", [])
                    or row["contract_version"] != "orchestration_contract.v1"):
                continue
            bindings[name] = {"owner": agent, "stage": op.stage, "node": row["node_id"],
                              "module": descriptor["id"], "version": descriptor["version"],
                              "contract": fingerprint([row["contract"], phase]),
                              "availability": reports.get(agent, {}).get(name, {}).get("status", "unknown")}
    return {"bindings": bindings, "graph": graph.id if graph else None,
            "equipment": _equipment(owner) if owner is not None else None,
            "graph_digest": graph_config_digest(graph) if graph else None}


class _State(TypedDict):
    evidence: str
    measurement: dict
    trace: list


def execute(recipe, bindings, points):
    """Simulate handoffs, evaluate real math, never call host or remote handlers."""
    from langgraph.graph import END, START as ENTRY, StateGraph

    def bind(name):
        op = OPERATIONS[name]
        binding = bindings[name]

        def step(state):
            if state["evidence"] != op.requires:
                raise ValueError("Missing rehearsal evidence")
            value = state["measurement"]
            if op.produces == "measurement":
                value = measure(recipe, points)
            if op.produces == "review" and not value:
                raise ValueError("A result is required for rehearsal review")
            receipt = {"operation": name, "owner": binding["owner"], "node": binding["node"],
                       "input": op.requires, "output": op.produces,
                       "kind": "calculation" if op.produces == "measurement" else "simulated"}
            return {"trace": [*state["trace"], receipt], "measurement": value, "evidence": op.produces}
        return step

    graph = StateGraph(_State)
    previous = ENTRY
    for name in recipe.operations:
        graph.add_node(name, bind(name))
        graph.add_edge(previous, name)
        previous = name
    graph.add_edge(previous, END)
    return graph.compile().invoke({"evidence": START[recipe.route], "trace": [], "measurement": {}})
