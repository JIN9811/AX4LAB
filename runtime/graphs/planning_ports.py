"""Project possible evidence fields from scoped owner and operation-phase contracts."""
from typing import Literal


def stage_operations(stage, capabilities):
    """A preparation helper is owned here but is not an independently dispatched stage."""
    capability = capabilities.get(stage, {})
    preparations = {phase['operation'] for phase in capability.get('phase_contracts', {}).values()
                    if phase.get('invocation', {}).get('kind') == 'stage_preparation'}
    return [operation for operation in capability.get('operations', ()) if operation not in preparations]


def evidence_ports(capability: dict, direction: Literal["input", "output"]) -> set[str]:
    fields = {"input": ("evidence_inputs", "requires"), "output": ("evidence_outputs", "produces")}
    broad, phase_field = fields[direction]
    ports = set(capability.get(broad, ()))
    for phase in capability.get("phase_contracts", {}).values():
        ports.update(phase[phase_field])
    return ports


def observation_dependency(inputs, plan):
    """Match the agent's declared feedback to one registered acquisition before the first endpoint."""
    basis = plan.get("design_basis") or {}
    if (inputs.get("source_policy") != "operator_and_current_capabilities" or
            basis.get("sampling_mode") != "adaptive" or basis.get("initial_observations") not in {"none", "new"}):
        return None
    caps = inputs["capabilities"]
    endpoints = {e.get("stage") for e in plan["protocol"]["endpoints"]}
    for index, step in enumerate(plan.get("steps", [])):
        selector = step["stage"]
        if selector in endpoints:
            break
        phases = list(caps.get(selector, {}).get("phase_contracts", {}).values())
        seeds = sorted({p["operation"] for p in phases if p["purpose"] == "sample_unobserved_parameter_point"
                        and p['operation'] in stage_operations(selector, caps)})
        matches = []
        for phase in phases:
            if phase["purpose"] != "choose_candidate_from_eligible_observation":
                continue
            for link in basis["handoffs"]:
                source, port = link["producer"], link["artifact"]
                if (link["consumer"] == selector and source in endpoints and port in phase["requires"]
                        and port in evidence_ports(caps.get(source, {}), "output")):
                    matches.append((source, port, phase))
        if len(matches) == 1:
            source, port, phase = matches[0]
            if step.get("operation") not in (None, phase["operation"], *seeds):
                continue
            return {"seed_visit": index, "selector": selector, "seed_operations": seeds,
                    "measured_at": source, "observation": port, "acquisition": phase["operation"],
                    "admission": phase["requires"], "candidate_outputs": phase["produces"]}
    return None
