"""Build a non-dispatching review from compiled metrics and host-owned evidence offers."""

from experiments.disconnected_lab import verification_kit_enabled
import os

from agents.analysis.research_protocols import PROTOCOLS
from agents.core.orchestrator.capabilities import OwnerCatalog
from app.research_measurements import PRODUCERS
from orchestrator.approval_binding import fingerprint
from tools.repository_layout.sandbox import require_boundary


def measurement_plan(controller, graph, effective):
    state = controller._state
    service = controller._deps.agent_context.tools.resource("objective.service")
    if service is None or service.store.load_binding(state.run_id) is None:
        return None
    compiled = service.compiled_for_run(state.run_id)
    selectors = compiled.spec.metadata.get("experimental_protocols")
    if selectors is None:
        return None
    metrics = compiled.validation.metric_ids
    specimen = (state.current_experiment_spec or {}).get("specimen_id")
    mode = getattr(state.mode, "value", state.mode)
    catalog = OwnerCatalog(controller._deps.agent_registry, graph, graph_root=controller._active_graph_module_root()).snapshot()
    stage_bindings = {}
    for row in catalog.bindings():
        if row["role"] == "stage_dispatch" and row["contract_status"] == "known" and row["executable"]:
            stage_bindings.setdefault(row["owner"], []).append(row)
    owners = {owner: rows[0] for owner, rows in stage_bindings.items() if len(rows) == 1 and catalog.registered(owner)}
    issues, protocols, inputs = [], [], {}
    plan = {"schema": "ax4lab.measurement_review.v1", "run_id": state.run_id,
            "specimen_id": specimen, "cycle": state.loop_count, "domain": effective.get("experiment_domain"),
            "objective_hash": compiled.objective_hash, "registry_version": compiled.registry.version_id,
            "objective_id": compiled.spec.objective_id, "objective_version": compiled.spec.version,
            "mode": mode, "evidence_mode": "test", "scope": "measurement_review_only", "graph_id": graph.id, "metrics": protocols, "requirements": inputs, "holds": issues}
    selected = effective.get("objective_type")
    expression = compiled.spec.expression
    if selected and expression.get("op") == "metric":
        metric = compiled.registry.get(expression["metric_id"])
        if str(selected).casefold() not in (metric.metric_id.casefold(), metric.source_path.rsplit(".", 1)[-1].casefold()):
            issues.append("The selected Live metric differs from the activated objective")
    if effective.get("objective_direction") and effective["objective_direction"] != compiled.spec.direction:
        issues.append("The selected Live direction differs from the activated objective")
    if not specimen:
        issues.append("A current specimen is required")
    if state.emergency_stop_requested or state.is_paused or controller._active_safety_sources():
        issues.append("An active run safety hold requires operator reconciliation")
    if not isinstance(selectors, dict) or set(selectors) != set(metrics):
        issues.append("Select one supported protocol for every objective and constraint metric")
        selectors = {}
    # Recorded offers may describe reviewable acquisition only inside the disconnected test environment.
    if not verification_kit_enabled():
        issues.append("Recorded evidence offers require disconnected test mode")
    else:
        try:
            require_boundary()
        except (RuntimeError, OSError, ValueError):
            issues.append("Disconnected test boundary is unverified")
    required_owners = set()
    for metric in metrics:
        registered = PROTOCOLS.get(metric)
        definition = compiled.registry.get(metric)
        if not registered or selectors.get(metric) != registered.method or definition.unit != registered.unit:
            issues.append(f"No exact experimental protocol for {metric}")
            protocols.append({"metric": metric, "unit": definition.unit, "protocol": None, "requires": []})
            continue
        required_owners.add(registered.owner)
        try:
            parameters = registered.parameters(compiled.spec)
        except ValueError as exc:
            issues.append(str(exc))
            parameters = None
        protocols.append({"metric": metric, "unit": definition.unit, "protocol": parameters,
                          "requires": list(registered.requires), "analysis_source": definition.source_path})
        for key in registered.requires:
            if key in inputs:
                continue
            producer = PRODUCERS[key]
            required_owners.add(producer.reporting_owner)
            try:
                offer = producer.resolve(controller, plan["evidence_mode"])
            except (ValueError, KeyError, OSError) as exc:
                inputs[key] = {"status": "unavailable"}
                issues.append(f"{key}: {exc}")
                continue
            report = catalog.cached_availability(producer.reporting_owner, offer["operation"], state)
            refs = report.get("evidence_refs")
            matching = (producer.reporting_owner in owners and report.get("status") == "ready"
                        and specimen and report.get("specimen_id") == specimen
                        and type(report.get("cycle")) is int and report["cycle"] == state.loop_count
                        and report.get("offer_sha256") == fingerprint(offer)
                        and report.get("source") == "recording_only" and report.get("mode") == plan["evidence_mode"]
                        and report.get("binding") == offer["binding"] and report.get("units") == offer["units"]
                        and isinstance(refs, list) and 0 < len(refs) <= 8
                        and all(isinstance(r, str) and 0 < len(r) <= 192 for r in refs))
            inputs[key] = {"offer": offer, "status": "ready" if matching else "hold"}
            if matching:
                inputs[key]["readiness"] = {k: report[k] for k in ("owner", "run_id", "specimen_id", "cycle", "source", "offer_sha256",
                                                                    "observed_at", "expires_at", "evidence_refs")}
            else:
                issues.append(f"{key} requires fresh, matching evidence for the selected binding, specimen and units")
    stages = {}
    for owner in sorted(required_owners):
        row = owners.get(owner)
        if row is None:
            issues.append(f"Missing or ambiguous active graph owner: {owner}")
            continue
        stages[owner] = {key: row[key] for key in ("node_id", "module_id", "handler", "contract_version", "contract")}
    plan["owners"] = stages
    plan["status"] = "hold" if issues else "ready_for_review"
    spec = state.current_experiment_spec or {}
    if not issues and spec.get("geometry_receipt"):
        from app.scientific_execution import design_anchor
        anchor = design_anchor(state, spec, compiled, inputs)
        if anchor is not None:
            plan["design_anchor"] = anchor
    plan["sha256"] = fingerprint(plan)
    return plan


def verify_displayed_plan(review):
    """Consent covers the displayable plan as well as the frozen setup and graph."""
    plan = review.get("measurement_plan")
    expected = review["identity"].get("measurement_plan_sha256")
    if plan is None and expected is None:
        return
    if (not isinstance(plan, dict) or not expected or plan.get("sha256") != expected
            or review.get("confirmed_measurement_sha256", expected) != expected
            or fingerprint({k: v for k, v in plan.items() if k != "sha256"}) != expected):
        raise ValueError("The displayed measurement plan changed; request a new review")
