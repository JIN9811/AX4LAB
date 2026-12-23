"""Check the scientific commitments of an authored route against scoped owner contracts."""
from collections import defaultdict
from typing import TypedDict

from graphs.planning_ports import evidence_ports, observation_dependency, stage_operations


class Finding(TypedDict):
    code: str
    detail: str
    evidence: list[str]


# These versioned envelopes are written/read under these fields by Analysis, BO and
# Design. Other similarly named fields are not evidence of a compatible schema.
_STATE_FIELDS = {
    "bo_observation.v1": "bo_observation",
    "next_design_request.v1": "next_design_request",
}


def evidence_bindings(capabilities: dict) -> dict[str, list[str]]:
    writes = {port for cap in capabilities.values() for port in evidence_ports(cap, "output")}
    reads = {port for cap in capabilities.values() for port in evidence_ports(cap, "input")}
    return {schema: [field] for schema, field in _STATE_FIELDS.items() if schema in writes and field in reads}


def _finding(code: str, detail: str, *evidence: str) -> Finding:
    return {"code": code, "detail": detail, "evidence": list(evidence)}


def _reachable(start: str, adjacency: dict[str, set[str]]) -> set[str]:
    """Return only destinations reached by a nonempty path."""
    seen = set()
    pending = list(adjacency.get(start, ()))
    while pending:
        stage = pending.pop()
        if stage not in seen:
            seen.add(stage)
            pending.extend(adjacency.get(stage, set()) - seen)
    return seen


def _control(inputs, edges, adaptive, findings):
    roles = inputs["roles"]
    guard = roles.get("guard")
    terminal = {roles[key] for key in ("success", "failure") if key in roles}
    guard_predicates = inputs["capabilities"].get(guard, {}).get("predicates", [])
    stop_signals = {signal: signal.rpartition(":")[2] for signal in guard_predicates
                    if signal.rpartition(":")[2] in {"stop", "error"}}
    taken = set()
    graph = defaultdict(set)
    for edge in edges:
        source, target, when = edge["source"], edge["target"], edge.get("when")
        if source == guard and when in stop_signals:
            taken.add(when)
            if target not in terminal or (stop_signals[when] == "error" and target != roles.get("failure")):
                findings.append(_finding("guard_terminal_outcome", "A declared stop or error outcome must end safely.", source, when, target))
        elif source not in terminal and target not in terminal:
            graph[source].add(target)
    if adaptive:
        for signal in sorted(stop_signals.keys() - taken):
            findings.append(_finding("guard_outcome_missing", "The repeating plan does not cover a published guard outcome.", guard, signal))
    return graph


def _check_handoffs(inputs, basis, stages, control, findings):
    capabilities = inputs["capabilities"]
    aliases = evidence_bindings(capabilities)
    valid = []
    seen = set()
    for handoff in basis["handoffs"]:
        producer, artifact, consumer, use = (handoff[key] for key in ("producer", "artifact", "consumer", "use"))
        key = producer, artifact, consumer
        if key in seen:
            findings.append(_finding("duplicate_handoff", "A data handoff needs one unambiguous trial scope.", *key))
            continue
        seen.add(key)
        outputs = evidence_ports(capabilities.get(producer, {}), "output")
        reads = evidence_ports(capabilities.get(consumer, {}), "input")
        if (producer not in stages or consumer not in stages or artifact not in outputs
                or not reads.intersection((artifact, *aliases.get(artifact, ())))):
            findings.append(_finding("handoff_port_mismatch", "Select active stages with a compatible published evidence output and input.", *key))
        elif consumer not in _reachable(producer, control):
            findings.append(_finding("handoff_unreachable", "The authored control flow cannot deliver this evidence to its consumer.", *key))
        else:
            valid.append((producer, artifact, consumer, use))
    return valid


def _feedback(endpoints, handoffs, control):
    same_trial = defaultdict(set)
    for producer, _, consumer, use in handoffs:
        if use == "same_trial":
            same_trial[producer].add(consumer)
    for endpoint in endpoints:
        influenced = {endpoint} | _reachable(endpoint, same_trial)
        for producer, _, consumer, use in handoffs:
            if use == "next_trial" and producer in influenced and endpoint in _reachable(consumer, control):
                return True
    return False


def _acquisition_evidence(capabilities, stages, endpoints, handoffs, control, steps, findings):
    for stage in sorted(stages):
        phases = capabilities.get(stage, {}).get("phase_contracts", {}).values()
        conditioned = [p for p in phases if p["purpose"] == "choose_candidate_from_eligible_observation"]
        if not conditioned:
            continue
        # Check the selected policy's numerical admission and proposal output. Optional
        # retrieval context or incidental telemetry cannot stand in for a measurement.
        chosen_ops = {step.get("operation") for step in steps if step.get("stage") == stage}
        relevant = []
        for phase in conditioned:
            measured = [(p, use) for p, a, c, use in handoffs if p in endpoints and a in phase["requires"] and c == stage]
            requests = [(c, use) for p, a, c, use in handoffs if p == stage and a in phase["produces"]]
            if measured or any(use == "next_trial" for _, use in requests) or phase["operation"] in chosen_ops:
                relevant.append((phase, measured, requests))
        if not relevant:
            continue
        inputs = {port for phase, _, _ in relevant for port in phase["requires"]}
        outputs = {port for phase, _, _ in relevant for port in phase["produces"]}
        observations = any(measured for _, measured, _ in relevant)
        candidates = any(requests for _, _, requests in relevant)
        if not observations:
            findings.append(_finding("admitted_observation_unproven",
                                     "The selected candidate policy needs a measured observation at its numerical admission boundary.",
                                     stage, *sorted(inputs)))
        if not candidates:
            findings.append(_finding("candidate_consumption_unproven",
                                     "The next candidate needs a declared downstream consumer for the proposed design.",
                                     stage, *sorted(outputs)))
        if observations and candidates and not any(
                "next_trial" in (observed_use, candidate_use) and measured_at in _reachable(candidate_user, control)
                for _, measured, requests in relevant
                for measured_at, observed_use in measured for candidate_user, candidate_use in requests):
            findings.append(_finding("acquisition_cycle_unproven",
                                     "The accepted observation and the candidate it informs must lead to a subsequent measurement.",
                                     stage, "choose_candidate_from_eligible_observation"))



def sampling_evidence(inputs: dict, proposal: dict) -> dict | None:
    """Project what the author was actually given, separately from the model's prose."""
    basis = proposal.get("design_basis") or {}
    if proposal.get("kind") != "plan" or basis.get("sampling_mode") != "adaptive":
        return None
    # This input contract carries registered scientific facts and aggregate campaign
    # summaries. No dataset loader or observation table is supplied to the author.
    evidence = {"initial_observations": basis["initial_observations"], "supplied_observation_rows": 0}
    study_id = proposal.get("study_id")
    history = inputs.get("studies", {}).get(study_id, {}).get("historical_campaign", {})
    count = history.get("completed_observations")
    if (history.get("status") == "verified" and history.get("scope") == "historical_observations_only"
            and type(count) is int and count >= 0):
        evidence["historical_summary"] = {"source_id": study_id, "completed_observations": count}
    return evidence


def _initial_decision(inputs, proposal, endpoint_stages, handoffs):
    """Resolve cold start from declared operations and evidence, never natural-language guesses."""
    basis = proposal["design_basis"]
    if basis["initial_observations"] not in {"none", "new"}:
        return None
    dependency = observation_dependency(inputs, proposal)
    if dependency:
        step = proposal["steps"][dependency["seed_visit"]]
        if step.get("operation") not in dependency["seed_operations"]:
            return _finding("initial_sampling_unresolved",
                            "The first visit precedes a new measurement. Bind it to an owner-published independent "
                            "sampling operation or revise the ordering. A prospective sample is not an observation.",
                            f"steps[{dependency['seed_visit']}]", dependency["observation"], dependency["acquisition"])
    for index, step in enumerate(proposal.get("steps", [])):
        stage = step["stage"]
        if stage in endpoint_stages:
            break
        phases = inputs["capabilities"].get(stage, {}).get("phase_contracts", {}).values()
        # A policy owner can expose both prior-independent sampling and subsequent fits.
        # Its mere presence before the first result does not imply premature fitting.
        cold_operations = {p["operation"] for p in phases if p["purpose"] == "sample_unobserved_parameter_point"
                           and p['operation'] in stage_operations(stage, inputs['capabilities'])}
        operation = step.get("operation")
        if operation in cold_operations:
            continue
        # An unspecified stage may bootstrap a prospective sample with its own registered
        # prior-independent operation. An explicitly selected numerical fit cannot do so.
        if operation is None and basis["initial_observations"] == "new" and cold_operations:
            continue
        for phase in phases:
            if phase["purpose"] != "choose_candidate_from_eligible_observation":
                continue
            transfers = any(p in endpoint_stages and c == stage and a in phase["requires"] for p, a, c, _ in handoffs)
            proposes = any(p == stage and a in phase["produces"] for p, a, _, _ in handoffs)
            if step.get("operation") == phase["operation"] or (transfers and proposes and not step.get("operation")):
                return _finding("initial_sampling_unresolved",
                                "The proposed decision appears before the first measurement. No numerical observation rows "
                                "were supplied for a fit at that point. Specify a supported cold start or fit after a "
                                "measured result; align the sampling explanation with that choice.",
                                f"steps[{index}]", phase["operation"], "design_basis.initial_observations", "protocol.sampling")
    return None


def plan_obligations(inputs: dict, proposal: dict) -> list[Finding]:
    """Return review findings only. The caller supplies a scoped packet and parsed proposal."""
    if proposal.get("kind") != "plan":
        return []
    findings = []
    endpoints = proposal["protocol"]["endpoints"]
    study_id = proposal.get("study_id")
    if study_id:
        study = inputs.get("studies", {}).get(study_id)
        fields = ("metric", "unit", "method")
        if not study:
            findings.append(_finding("unknown_study", "The selected study is absent from the retrieved evidence.", study_id))
        elif len(endpoints) != 1 or any(endpoints[0].get(key) != study.get(key) for key in fields):
            findings.append(_finding("study_endpoint_mismatch", "The proposed endpoint must match the selected study's metric, unit and measurement method together.", study_id, *(str(study.get(key)) for key in fields)))

    basis = proposal.get("design_basis")
    if not basis:
        findings.append(_finding("design_basis_missing", "Describe fixed or adaptive sampling and the evidence passed between selected owners."))
        return findings
    if basis.get("initial_observations") == "available_rows":
        # The current planner receives study summaries but no admitted row-level dataset.
        findings.append(_finding("initial_rows_unavailable", "No row-level observation dataset is supplied to this plan. Aggregate study counts cannot initialize a numerical fit.", "initial_observations"))
    edges = [action for action in proposal["graph_edit"]["actions"] if action["op"] == "connect"]
    stages = {edge[key] for edge in edges for key in ("source", "target")}
    adaptive = basis["sampling_mode"] == "adaptive"
    control = _control(inputs, edges, adaptive, findings)
    handoffs = _check_handoffs(inputs, basis, stages, control, findings)
    endpoint_stages = {ep["stage"] for ep in endpoints if ep.get("stage")}
    if adaptive:
        initial = _initial_decision(inputs, proposal, endpoint_stages, handoffs)
        if initial:
            findings.append(initial)
        if not _feedback(endpoint_stages, handoffs, control):
            findings.append(_finding("adaptive_feedback_unproven", "Show how a measured endpoint influences a subsequent trial and how that trial reaches measurement again.", *sorted(endpoint_stages)))
        _acquisition_evidence(inputs["capabilities"], stages, endpoint_stages, handoffs, control, proposal.get("steps", []), findings)
    elif any(handoff["use"] == "next_trial" for handoff in basis["handoffs"]):
        findings.append(_finding("fixed_plan_next_trial", "Fixed sampling cannot claim a data-dependent next trial.", "sampling_mode"))
    return findings
