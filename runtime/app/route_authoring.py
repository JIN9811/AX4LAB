"""Author a reviewable experiment itinerary against installed LangGraph contracts."""
from collections import Counter
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from agents.core.orchestrator.capabilities import OwnerCatalog
from agents.core.orchestrator.experiment_route import Endpoint as Endpoint, ExperimentProtocol, ShortText, Step
from app import gyroid_study
from graphs import review_catalog
from graphs.agent_edits import GraphEditProgram, authoring_palette
from graphs.schema import GraphConfig
from graphs.compiler import ATRLangGraphCompiler
from orchestrator.approval_binding import fingerprint, graph_config_digest


class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    kind: Literal["plan", "clarify"]
    language: Literal["ko", "en"]
    summary: str = Field(min_length=1, max_length=500)
    graph_id: str | None
    study_id: ShortText | None = None
    steps: list[Step] = Field(max_length=32)
    protocol: ExperimentProtocol | None = None
    graph_edit: GraphEditProgram | None = None


def scoped_reports(controller, agent_names):
    state = controller._state
    reports = state.run_metadata.get("availability_reports") or {}
    specimen = (state.current_experiment_spec or {}).get("specimen_id")
    views = {}
    if not isinstance(reports, dict):
        raise ValueError("Invalid owner availability inventory")
    for owner in sorted(set(agent_names).intersection(reports)):
        entries = reports[owner]
        if not isinstance(entries, dict) or len(entries) > 32:
            raise ValueError("Unreviewable owner availability inventory")
        for op, raw in entries.items():
            if not isinstance(raw, dict) or not isinstance(op, str) or not 0 < len(op) <= 128:
                continue
            if (raw.get("run_id") != state.run_id or raw.get("owner") != owner or raw.get("capability") != op
                    or raw.get("cycle", state.loop_count) != state.loop_count or raw.get("specimen_id", specimen) != specimen):
                continue
            view = OwnerCatalog._availability(owner, op, state, raw)
            if view.get("mode") != state.mode.value:
                continue
            identity = {k: raw.get(k) for k in ("owner", "capability", "run_id", "cycle", "specimen_id", "mode",
                        "source", "binding", "observed_at", "expires_at", "evidence_refs", "offer_sha256", "request_sha256")}
            # A ready operation does not imply that it measures any particular quantity.
            quantity, units = raw.get("quantity"), raw.get("units")
            output = {}
            if (type(raw.get("cycle")) is int and raw["cycle"] == state.loop_count and raw.get("specimen_id") == specimen
                    and isinstance(raw.get("source"), str) and raw["source"].strip()
                    and isinstance(quantity, str) and 0 < len(quantity.strip()) <= 160
                    and isinstance(units, list) and len(units) == 1 and isinstance(units[0], str)
                    and 0 < len(units[0].strip()) <= 32):
                output = {"quantity": quantity, "units": units.copy()}
            views.setdefault(owner, {})[op] = {"status": view["status"], "source": str(view.get("source") or "unspecified")[:96],
                                               "receipt": fingerprint({**identity, **output}), **output}
    return views


def environment_evidence(controller, owners):
    health = controller._state.device_health or {}
    if len(health) > 64 or any(not isinstance(k, str) or not isinstance(v, str) or
                               len(k) > 128 or len(v) > 256 for k, v in health.items()):
        raise ValueError("Unreviewable device health snapshot")
    from experiments.device_selection import selection
    root = getattr(getattr(controller, "_paths", None), "memory_root", None)
    devices = selection(root) if root is not None else {}
    return {"owner_reports": scoped_reports(controller, owners), "device_health": dict(health),
            **({"experiment_devices": devices} if devices else {})}


def inventory(controller, *, include_studies=True, include_measurement_plan=False):
    root = controller._paths.runtime_root / "graphs"
    names = sorted(controller._deps.agent_registry.names())
    installed = review_catalog.config_items(root / "configs", "atr_closed_loop")
    selected = getattr(controller, "_experiment_selection", None)
    if selected and selected["id"] not in {item[0] for item in installed}:
        active_graph = controller._active_graph_config()
        if not active_graph or active_graph.id != selected["id"]:
            raise ValueError("Selected experiment is unavailable.")
        installed = [(active_graph.id, controller._active_graph_config_path, active_graph), *installed]
    configs, choices = {}, []
    ids = Counter(key for key, _, _ in installed)
    for key, _, graph in installed:
        if ids[key] != 1 or len(graph.stage_dispatch) > 64:
            continue
        nodes = {n.id: n for n in graph.nodes}
        stages = {}
        for stage, node_id in graph.stage_dispatch.items():
            node = nodes.get(node_id)
            if node is None:
                break
            owner = node.handler.removeprefix("agent.") if node.handler.startswith("agent.") else None
            if owner and owner not in names:
                break
            stages[stage] = {"label": node.label, "owner": owner,
                             "next": [{k: e[k] for k in ("to_stage", "condition")}
                                      for e in graph.transition_candidates(stage)]}
        else:
            if key in configs or len(choices) >= 24:
                raise ValueError("Ambiguous or oversized installed graph catalog")
            configs[key] = graph
            choices.append({"id": key, "name": graph.name, "version": graph.version, "digest": graph_config_digest(graph),
                            "stages": stages, "terminal": graph.terminal_stages})
    for choice in choices:
        choice["editor"] = authoring_palette(configs[choice["id"]], configs)
    owner_names = sorted({s["owner"] for g in choices for s in g["stages"].values() if s["owner"]})
    from app.scientific_review import measurement_plan
    from agents.analysis.research_protocols import PROTOCOLS
    from app.research_measurements import PRODUCERS
    active = controller._active_graph_config()
    plan = measurement_plan(controller, active, {}) if active is not None else None
    objective = None
    if plan:
        objective = {key: plan[key] for key in ("objective_hash", "metrics", "holds", "sha256")}
        objective["required_stages"] = sorted({row["node_id"] for row in plan["owners"].values()})
    else:
        service = controller._deps.agent_context.tools.resource("objective.service")
        run_id = controller._state.run_id
        if service is not None and service.store.load_binding(run_id) is not None:
            bound = service.compiled_for_run(run_id)
            objective = {"objective_hash": bound.objective_hash, "required_stages": [],
                         "metrics": [{"metric": m, "unit": bound.registry.get(m).unit, "protocol": None}
                                     for m in bound.validation.metric_ids],
                         "holds": ["Select measurement protocols for the activated objective and its constraints."]}
    protocols = {m: {"unit": p.unit, "method": p.method, "owner": p.owner,
                     "requires": list(p.requires),
                     "source_owners": sorted({PRODUCERS[r].reporting_owner for r in p.requires if r in PRODUCERS}),
                     "missing_sources": [r for r in p.requires if r not in PRODUCERS],
                     "requires_objective_parameters": bool(p.metadata_contract)}
                 for m, p in PROTOCOLS.items()}
    context = {"graphs": choices, **environment_evidence(controller, owner_names),
                     "metric_protocols": protocols, "objective": objective,
                     "study_references": gyroid_study.references(controller._paths.runtime_root) if include_studies else {}}
    if include_measurement_plan:
        context["execution_measurement_plan"] = plan
    return configs, context, owner_names


def environment_digest(context, study_id=None):
    # Unselected references never invalidate a pre-existing review's environment fingerprint.
    scope = {key: value for key, value in context.items() if key != "study_references"}
    if study_id is not None:
        scope["selected_study"] = context.get("study_references", {}).get(study_id)
    return fingerprint(scope)


def measurement_method_issue(endpoint, registered, *, explicit=False):
    """Validate registry identity only; source ownership and reviewed parameters remain separate gates."""
    if not registered:
        return None
    method = endpoint.get("method")
    if explicit and method is None:
        return "missing"
    if endpoint["unit"] != registered["unit"] or (method is not None and method != registered["method"]):
        return "mismatch"
    if endpoint.get("operation") is not None:
        return "registry_operation"
    return None


def review_protocol(protocol, stages, context, language="en", *, study_reference=None, authored=False, study_scope=None):
    if protocol is None:
        raise ValueError("A proposed plan requires an experimental protocol.")
    def message(english, korean):
        return korean if language == "ko" else english

    review = protocol.model_dump()
    holds = []
    bound_metrics = {m["metric"]: m for m in (context.get("objective") or {}).get("metrics", [])}
    if study_reference and len(review["endpoints"]) != 1:
        raise ValueError("The registered study has one historical endpoint.")
    provided = set()
    if protocol.replicates is None:
        holds.append(message("Specify the number of independent replicates per condition.",
                                 "조건별 독립 반복 수를 지정해 주세요."))
    for endpoint in review["endpoints"]:
        metric = endpoint["metric"]
        if metric in provided:
            raise ValueError(f"Duplicate experimental endpoint: {metric}")
        provided.add(metric)
        registered = context.get("metric_protocols", {}).get(metric)
        proposed_method = endpoint.get("method")
        if proposed_method is None:
            endpoint.pop("method", None)
            # Identical metric names and units can refer to different source masses or loading intervals.
            if authored and (study_reference or measurement_method_issue(endpoint, registered, explicit=bool(registered and registered.get("requires_objective_parameters"))) == "missing"):
                endpoint["binding"] = "unverified"
                holds.append(message(f"{metric}: specify the proposed measurement method so its sources and conditions can be checked.",
                                     f"{metric}: 자료 출처와 조건을 확인할 수 있도록 사용할 측정법을 명시해 주세요."))
                continue
        if study_reference:
            if authored and study_scope is None:
                raise ValueError("The authored study method needs its scoped measurement owners and same-trial evidence contracts.")
            gyroid_study.bind_endpoint(endpoint, stages, study_reference, bound_metrics, study_scope=study_scope)
            continue
        endpoint["binding"] = "unverified"
        selected = [i for i, s in enumerate(stages) if s["stage"] == endpoint["stage"]]
        if len(selected) != 1:
            holds.append(message(f"{metric}: select one identifiable measurement stage on this route.",
                                 f"{metric} 측정값을 기록할 단계를 하나 지정해 주세요."))
            continue
        i = selected[0]
        stage = stages[i]
        if registered:
            available_owners = {s["owner"] for s in stages[:i+1]}
            if (registered.get("missing_sources") or measurement_method_issue(endpoint, registered) or registered["owner"] != stage["owner"]
                    or not set(registered["source_owners"]) <= available_owners):
                holds.append(message(f"{metric}: the registered unit, Analysis stage and preceding evidence sources must match.",
                                 f"{metric}의 등록 단위, 분석 단계, 선행 측정 자료가 일치해야 합니다."))
                continue
            endpoint.update(binding="registered_protocol", method=registered["method"], requires=registered["requires"])
            if authored and proposed_method is None:
                endpoint["method_source"] = "metric_registry"
            if registered.get("requires_objective_parameters") and metric not in bound_metrics:
                holds.append(message(f"{metric}: the registered method needs a bound objective with reviewed measurement parameters.",
                                 f"{metric}의 측정 조건을 확인하고 해당 목표에 연결해 주세요."))
        else:
            op = endpoint["operation"]
            report = context["owner_reports"].get(stage["owner"], {}).get(op, {})
            if (endpoint.get("method") or not op or stage["operation"] != op or report.get("status") != "ready"
                    or report.get("quantity") != metric or report.get("units") != [endpoint["unit"]]):
                holds.append(message(f"{metric}: no matching registered measurement or current owner-reported output in {endpoint['unit']}.",
                                 f"{metric}의 단위 {endpoint['unit']}에 맞는 등록 측정법이나 유효한 장비 보고가 없습니다."))
                continue
            endpoint.update(binding="reported_operation", source=report["source"], receipt=report["receipt"])
        if metric in bound_metrics:
            bound = bound_metrics[metric]
            parameters = bound.get("protocol")
            if (bound["unit"] != endpoint["unit"] or not isinstance(parameters, dict)
                    or not registered or parameters.get("method") != registered["method"]):
                holds.append(message(f"{metric}: resolve the active objective's unit and measurement protocol.",
                                 f"{metric}의 단위와 측정법을 현재 목표에 맞게 확인해 주세요."))
            else:
                endpoint["parameters"] = parameters
    for missing in sorted(bound_metrics.keys() - provided):
        holds.append(message(f"{missing}: the plan omits an active objective or constraint metric.",
                                 f"목표 또는 제약 조건에 필요한 측정 항목 {missing}이 계획에서 빠졌습니다."))
    return review, holds


def draft_header(answer, context, owners, previous, trigger, model):
    return {"summary": answer.summary, "model": model, "trigger": trigger, "environment": environment_digest(context, answer.study_id),
               "owner_names": owners, "availability_digest": fingerprint({
                   k: context[k] for k in ("owner_reports", "device_health", "experiment_devices") if k in context}),
               "revision": 1 + (previous or {}).get("revision", 0), "parent_digest": (previous or {}).get("digest"),
               "kind": answer.kind, "language": answer.language, "stages": [], "transitions": []}


def stage_projection(step, owner, node_id, label, report):
    return {"stage": step.stage, "node": node_id, "label": label, "purpose": step.purpose, "owner": owner,
            "operation": step.operation, "reported_status": report.get("status", "unknown") if owner else None,
            "report_source": report["source"] if step.operation and report else None}


def review_step(step, owner, node_id, label, context):
    reports = context["owner_reports"].get(owner, {})
    if step.operation is not None and step.operation not in reports:
        raise ValueError("The operation is absent from this owner's scoped reports")
    status = reports.get(step.operation, {}).get("status", "unknown") if owner else None
    if reports and all(r["status"] in {"blocked", "busy", "unavailable"} for r in reports.values()) and not step.operation:
        raise ValueError(f"No reported operation is available for {owner}; select an alternative or clarify.")
    if step.operation and status != "ready":
        raise ValueError(f"The proposed operation {step.operation} is {status}; revise the experiment or clarify.")
    return stage_projection(step, owner, node_id, label, reports.get(step.operation, {}))


def build_draft(controller, raw, configs, context, owners, previous, trigger, model):
    answer = Proposal.model_validate(raw)
    compact = draft_header(answer, context, owners, previous, trigger, model)
    if answer.kind == "clarify":
        if answer.study_id is not None or answer.graph_id is not None or answer.steps or answer.protocol is not None or answer.graph_edit is not None:
            raise ValueError("Clarification cannot carry a graph, stages or experimental protocol")
    else:
        graph = configs.get(answer.graph_id)
        if graph is None:
            raise ValueError("The selected graph is not registered")
        if answer.study_id is not None:
            from app.planning_dialogue import dialogue_for
            compact["study_reference"] = gyroid_study.selected_reference(
                context, answer.study_id, graph, controller._paths.runtime_root, dialogue_for(controller).values())
        if answer.graph_edit is not None:
            from app.route_editor import native_document
            document = native_document(controller, configs, graph.id, answer.graph_edit)
            graph = GraphConfig.model_validate(document.pop("graph"))
            # Persist only the authored operations and digests. The IDE reconstitutes the full document on demand.
            compact["ide_edit"] = {key: document[key] for key in ("base_graph_id", "base_digest", "graph_digest", "actions")}
            compact["ide_edit"]["title"] = answer.graph_edit.title
        order = [s.stage for s in answer.steps]
        starts = [n.stage for n in graph.nodes if n.handler == "runtime.idle" and n.stage
                  and graph.stage_dispatch.get(n.stage) == n.id]
        if (len(starts) != 1 or len(order) < 2 or order[0] != starts[0] or order[-1] not in graph.terminal_stages
                or order[-1] == "error" or any(s in graph.terminal_stages for s in order[:-1])):
            raise ValueError("Select a complete experimental path from the registered initial stage to a successful terminal")
        if graph.metadata.get("safety", {}).get("guardian_required") and "guardian" not in order:
            raise ValueError("The planned itinerary must include its required Guardian gate")
        nodes = {node.id: node for node in graph.nodes}
        for step in answer.steps:
            if step.stage not in graph.stage_dispatch:
                raise ValueError("Unknown stage in proposed itinerary")
            node = nodes[graph.stage_dispatch[step.stage]]
            owner = node.handler.removeprefix("agent.") if node.handler.startswith("agent.") else None
            compact["stages"].append(review_step(step, owner, node.id, node.label, context))
        for a, b in zip(order, order[1:]):
            edges = [e for e in graph.transition_candidates(a) if e["to_stage"] == b]
            if len(edges) != 1:
                raise ValueError(f"Missing or ambiguous installed transition: {a} → {b}")
            compact["transitions"].append({k: edges[0][k] for k in ("from_stage", "to_stage", "condition", "default")})
        if answer.graph_edit is None:
            compiler = ATRLangGraphCompiler(graph, review_catalog.review_handlers(controller._deps.agent_registry.names()),
                                            module_ids=review_catalog.module_ids(controller._paths.runtime_root / "graphs/modules"))
            compiler.compile()
        if context["objective"]:
            obj = context["objective"]
            compact["objective_hash"] = obj["objective_hash"]
            compact["objective_holds"] = list(obj["holds"])
            missing = set(obj["required_stages"]) - {s["node"] for s in compact["stages"]}
            if missing:
                compact["objective_holds"].append("Active objective also requires: " + ", ".join(sorted(missing)))
        compact["protocol"], compact["protocol_holds"] = review_protocol(
            answer.protocol, compact["stages"], context, answer.language, study_reference=compact.get("study_reference"))
        compact.update(graph_id=graph.id, graph_version=graph.version, graph_digest=graph_config_digest(graph))
        used = {s["owner"] for s in compact["stages"] if s["owner"]}
        compact["reports"] = {owner: {op: row["status"] for op, row in context["owner_reports"].get(owner, {}).items()}
                              for owner in sorted(used)}
    if previous:
        old = [s["stage"] for s in previous["stages"]]
        new = [s["stage"] for s in compact["stages"]]
        compact["change"] = {"previous_graph": previous.get("graph_id"), "added": [s for s in new if s not in old],
                             "removed": [s for s in old if s not in new], "order_changed": old != new,
                             "previous_summary": previous["summary"], "revised_steps": [
                                 s["stage"] for i, s in enumerate(compact["stages"]) if i < len(old)
                                 and old[i] == s["stage"] and any(s[k] != previous["stages"][i][k] for k in ("purpose", "operation"))]}
    return compact


def verify_draft(draft):
    if not isinstance(draft, dict) or draft.get("digest") != fingerprint({k: v for k, v in draft.items() if k != "digest"}):
        raise ValueError("The recorded route draft has changed")
