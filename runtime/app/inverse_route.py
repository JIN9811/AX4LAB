"""Review the registered agent's graph without substituting an installed workflow."""
from functools import partial
from hashlib import sha256
import json
from time import monotonic

from httpx import HTTPError

from agents.core.orchestrator.decision import FEEDBACK_EDIT, feedback_review_codes
from agents.core.orchestrator.experiment_route import observe_route_build
from agents.core.orchestrator.operator_revision import (
    RejectedOperatorDelta, build_revision_packet, canonical_edits, correction_edits_document, correction_question, document_goals, read_operator_document,
    restore_effective_plan,
)
from agents.core.orchestrator.revision_feedback import correction_format
from agents.core.orchestrator.route_amendment import apply_amendment
from agents.core.orchestrator.route_table import AuthoredPlanConflict, RouteDecisionConflict
from app import gyroid_study
from app.plan_obligations import evidence_bindings, plan_obligations, sampling_evidence
from app.planning_brief import equipment_bindings, update_brief
from app.route_equipment import equipment_for_planning, skill_references
from app.inverse_authoring import blind_context
from app.inverse_match import compare_proposal
from app.route_authoring import draft_header, environment_digest, inventory, measurement_method_issue, review_protocol, review_step, stage_projection, verify_draft
from graphs.behavior_review import behavior_findings, exercise_examples
from graphs.agent_route_preview import compile_agent_route
from graphs.review_branch_evidence import branch_review_findings
from orchestrator.approval_binding import fingerprint


def _inputs(controller, context, setup):
    return blind_context(controller._paths.runtime_root, controller._deps.agent_registry, context, setup=setup)


def _knowledge_query(message, brief):
    initial = brief["initial_request"]
    # Recover the subject of a short answer. Earlier context is not a command to repeat that study.
    return message if initial == message else initial + "\n" + message


def _grounded_inputs(controller, context, setup, query, include_history=True, include_skills=True):
    inputs = _inputs(controller, context, setup)
    registry = controller._deps.agent_registry
    if "knowledge_agent" not in registry.active_names():
        raise ValueError("The registered KnowledgeAgent is unavailable for this experiment review.")
    owner = registry.get("knowledge_agent")
    refs = context["study_references"]
    studies = {key: {"title": refs[key]["title"], "revision": refs[key]["sha256"],
                     "aliases": refs[key].get("search_aliases", gyroid_study.search_aliases(refs[key])), "facts": facts}
               for key, facts in inputs["studies"].items()}
    if include_history:
        for key, study in studies.items():
            study["read_trial_history"] = partial(gyroid_study.trial_history, controller._paths.runtime_root, refs[key])
    evidence = owner.get_route_evidence(controller._deps.agent_context, query=query, studies=studies)
    if evidence["owner"] != owner.name:
        raise ValueError("The Knowledge source owner has changed.")
    # A stored study is optional reference material. Unrelated records are not model input.
    inputs["studies"] = {row["source_id"]: row["facts"] for row in evidence["sources"] if row["source_id"] in studies}
    inputs["knowledge_evidence"] = {**evidence, "sources": [
        {key: value for key, value in row.items() if key != "facts" or row["source_id"] not in inputs["studies"]}
        for row in evidence["sources"]]}
    inputs["equipment"] = equipment_for_planning(controller, context)
    if include_skills:
        inputs["equipment"]["skill_catalog"] = skill_references(controller)
    return inputs, evidence


def independent_review(draft):
    return ((draft or {}).get("inverse_design") or {}).get("input_contract_version") == 5


def _author_inputs(controller, context, setup, query):
    # Historical findings and study-derived parameters are available to old receipt verification only.
    current = {**context, "study_references": {}, "independent_setup_parameters": True}
    inputs, evidence = _grounded_inputs(controller, current, setup, query, include_history=False)
    if evidence["sources"]:
        raise ValueError("Knowledge supplied an unscoped study to an independent planning request.")
    inputs["source_policy"] = "operator_and_current_capabilities"
    return inputs, evidence


def activation_digest(controller, owners):
    return fingerprint(sorted(set(owners).intersection(controller._deps.agent_registry.active_names())))


def verify_scope(controller, draft, context, setup):
    source_version = draft["inverse_design"].get("study_evidence_version", 0)
    if type(source_version) is not int or source_version not in (0, 1):
        raise ValueError("Unsupported study evidence version. Request a new route review.")
    version = draft["inverse_design"].get("input_contract_version", 1)
    if type(version) is not int or version not in (1, 2, 3, 4, 5):
        raise ValueError("Unsupported route input contract. Request a new route review.")
    if "knowledge_evidence" in draft:
        query = _knowledge_query(draft["inverse_design"]["operator_request"], draft["planning_brief"])
        if version == 5:
            inputs, _ = _author_inputs(controller, context, setup, query)
        else:
            inputs, _ = _grounded_inputs(controller, context, setup, query, bool(source_version), version >= 4)
    else:
        inputs = _inputs(controller, context, setup)
    if version < 3:
        # Historical seals cover only the capability contract exposed to that author.
        extra = {"phase_contracts"}
        if version == 1:
            extra.update({"evidence_inputs", "evidence_outputs", "predicates"})
        inputs = {**inputs, "capabilities": {
            name: {key: value for key, value in row.items() if key not in extra}
            for name, row in inputs["capabilities"].items()
        }}
    else:
        inputs = {**inputs, "evidence_bindings": evidence_bindings(inputs["capabilities"])}
    if fingerprint(inputs) != draft["inverse_design"]["inputs_digest"]:
        raise ValueError("Available capabilities or scientific conditions changed. Request a new route review.")
    return inputs


def _unreported_software_inputs(step, owner, inputs, registry):
    """Only active, explicitly device-free software phases can be shown pending an owner report."""
    module = registry.module_for_agent(owner)
    if module is None or owner not in registry.active_names():
        return None
    descriptor = module.describe()
    deps = descriptor.get("dependencies") or {}
    capability = inputs["capabilities"].get(step.stage, {})
    if (deps.get("direct_device_effect") is not False or deps.get("bridge_modules") != []
            or step.operation not in descriptor.get("capabilities", ()) or step.operation not in capability.get("operations", ())):
        return None
    phases = [p for p in capability.get("phase_contracts", {}).values() if p["operation"] == step.operation]
    return list(phases[0]["requires"]) if len(phases) == 1 else None


def _scientific_review(candidate, graph, configs, context, draft, setup, inputs, registry):
    nodes = {n["id"] for n in graph["nodes"]}
    # Capability ownership was checked for ambiguity when the agent's input was built.
    bindings = {stage: row for choice in context["graphs"] for stage, row in choice["stages"].items()
                if stage in nodes}
    stages = []
    for step in candidate.steps:
        binding = bindings[step.stage]
        owner = binding["owner"]
        if step.operation and inputs.get("source_policy") == "operator_and_current_capabilities":
            capability = inputs["capabilities"].get(step.stage, {})
            if not owner or step.operation not in capability.get("operations", ()):
                raise ValueError("The selected operation is not registered for this stage owner.")
            report = context["owner_reports"].get(owner, {}).get(step.operation, {})
            stage = stage_projection(step, owner, step.stage, binding["label"], report)
            phases = [p for p in capability.get("phase_contracts", {}).values() if p["operation"] == step.operation]
            if len(phases) == 1:
                stage["required_inputs"] = list(phases[0]["requires"])
            if report.get("status") != "ready":
                if candidate.language == "ko":
                    stage["availability_hold"] = f"{owner}의 {step.operation} 연산은 검토안에 선택됐지만 준비 상태가 {stage['reported_status']}입니다."
                else:
                    stage["availability_hold"] = f"{owner} selected {step.operation} for review; readiness is {stage['reported_status']}."
            stages.append(stage)
            continue
        requirements = None
        if step.operation and owner and step.operation not in context["owner_reports"].get(owner, {}):
            requirements = _unreported_software_inputs(step, owner, inputs, registry)
        if requirements is None:
            stage = review_step(step, owner, step.stage, binding["label"], context)
        else:
            stage = stage_projection(step, owner, step.stage, binding["label"], {})
            stage["required_inputs"] = requirements
            if candidate.language == "ko":
                stage["availability_hold"] = f"{owner}의 {step.operation} 연산은 등록되어 있으나 현재 준비 보고가 없습니다."
            else:
                stage["availability_hold"] = f"{owner} registered {step.operation} but has no scoped readiness report."
        stages.append(stage)
    draft["stages"] = stages
    reference = draft.get("study_reference")
    if reference:
        gyroid_study.validate_setup(reference, setup)
    study_scope = None
    if reference:
        basis = draft["inverse_design"].get("design_basis") or {}
        study_scope = {"capabilities": inputs["capabilities"], "handoffs": basis.get("handoffs", ()), "setup": setup}
    draft["protocol"], draft["protocol_holds"] = review_protocol(
        candidate.protocol, draft["stages"], context, candidate.language,
        study_reference=reference, authored=True, study_scope=study_scope)
    draft["protocol_holds"].extend(s["availability_hold"] for s in stages if "availability_hold" in s)
    objective = context["objective"]
    if objective:
        draft["objective_hash"] = objective["objective_hash"]
        draft["objective_holds"] = list(objective["holds"])
        # Objective bindings use registered node IDs; accept only an unambiguous binding for this stage.
        bound = set()
        for s in candidate.steps:
            ids = {cfg.stage_dispatch[s.stage] for cfg in configs.values() if s.stage in cfg.stage_dispatch}
            if len(ids) == 1:
                bound.update(ids)
        missing = set(objective["required_stages"]) - bound
        if missing:
            draft["objective_holds"].append("Active objective requires: " + ", ".join(sorted(missing)))


def _branch_review(graph, inputs, draft):
    handoffs = []
    edit = draft["inverse_design"].get("operator_edit")
    if edit and edit.get("canvas_completion"):
        from app.operator_canvas import canvas_display
        handoffs = canvas_display(draft, edit).get("handoffs", [])
    elif edit and edit.get("feedback_replan"):
        handoffs = edit["feedback_replan"]["handoffs"]
    return branch_review_findings(graph, owner_capabilities=inputs["capabilities"], roles=inputs["roles"],
                                  handoffs=handoffs)


def _review_attempt(candidate, inputs):
    return _inspect_attempt(candidate, inputs)[:3]


def _inspect_attempt(candidate, inputs, *, native=True):
    supplied = {row["source_id"] for row in inputs["knowledge_evidence"]["sources"]}
    findings = []
    if candidate.study_id is not None and candidate.study_id not in inputs["studies"]:
        findings.append({"code": "unverified_study", "detail": "No current planning input supports this study ID.",
                         "evidence": ["study_id"]})
    if len(set(candidate.evidence_ids)) != len(candidate.evidence_ids) or not set(candidate.evidence_ids) <= supplied:
        findings.append({"code": "unverified_citation", "detail": "Citations must be distinct sources in the retrieved evidence.",
                         "evidence": ["knowledge_evidence.sources", "evidence_ids"]})
    try:
        bindings = equipment_bindings(candidate, inputs["equipment"])
    except ValueError as exc:
        bindings = []
        findings.append({"code": "unverified_equipment", "detail": str(exc)[:400],
                         "evidence": ["equipment.devices", "equipment_bindings"]})
    if candidate.kind == "clarify":
        return None, bindings, findings, None
    findings.extend(plan_obligations(inputs, candidate.model_dump(exclude_none=True)))
    if inputs.get("source_policy") == "operator_and_current_capabilities":
        for index, endpoint in enumerate(candidate.protocol.endpoints):
            contract = inputs.get("metric_protocols", {}).get(endpoint.metric)
            issue = measurement_method_issue(endpoint.model_dump(), contract,
                                             explicit=bool(contract and contract.get("requires_objective_parameters")))
            if issue:
                detail = (f"Endpoint {index} ({endpoint.metric}) uses the registered protocol. "
                          "Leave its operation null; a stage operation is a separate choice."
                          if issue == "registry_operation" else
                          f"Endpoint {index} ({endpoint.metric}) must explicitly match the registered "
                          f"method {contract['method']} and unit {contract['unit']}. Source evidence and "
                          "reviewed measurement parameters are still required before execution.")
                findings.append({"code": "measurement_method_unresolved", "detail": detail,
                    "evidence": [f"protocol.endpoints.{index}", "metric_protocols"]})
    compiler_error = None
    try:
        graph = compile_agent_route(candidate, inputs)
    except ValueError as exc:
        findings.append({"code": "invalid_graph", "detail": str(exc)[:400], "evidence": ["graph_edit", "steps"]})
        graph = None
        compiler_error = exc
        if inputs.get("source_policy") == "operator_and_current_capabilities":
            pairs = {(a.source, a.target) for a in candidate.graph_edit.actions if a.op == "connect"}
            itinerary = [step.stage for step in candidate.steps]
            missing = list(dict.fromkeys((s, t) for s, t in zip(itinerary, itinerary[1:]) if (s, t) not in pairs))
            if missing:
                findings.append({"code": "invalid_graph", "detail": "Connections omitted from the author's own itinerary: "
                                 + ", ".join(f"{s} → {t}" for s, t in missing), "evidence": ["graph_edit", "steps"]})
    if graph is not None and native:
        branches = branch_review_findings(graph, owner_capabilities=inputs["capabilities"], roles=inputs["roles"],
                                          handoffs=[])
        findings.extend(_branch_finding(row) for row in branches)
    intent = inputs.get("behavioral_intent")
    if graph is not None and intent:
        findings.extend(behavior_findings(exercise_examples(graph, inputs["capabilities"], intent["examples"])))
        if intent["kind"] == "clarify":
            findings.append({"code": "intent_needs_clarification", "detail": intent["explanation"],
                             "evidence": ["operator_text"]})
    return graph, bindings, findings, compiler_error


async def _review_with_author(propose, amend, ctx, request, scope, prior_request, prior_design, timeout_s, unchanged,
                              *, progress=None):
    deadline = monotonic() + timeout_s
    with observe_route_build(scope, progress):
        initial = await propose(ctx, request=request, inputs=scope, previous_operator_request=prior_request,
                                previous_design=prior_design, timeout_s=timeout_s)
    unchanged()
    candidate = initial.candidate
    author_trace = {"author_correction": initial.correction} if initial.correction else {}
    if progress and candidate.graph_edit:
        await progress("checking_transitions", candidate.graph_edit)
    graph, bindings, findings = _review_attempt(candidate, scope)
    if not findings:
        status = "clarify" if candidate.kind == "clarify" else "accepted"
        return initial, candidate, bindings, graph, {"status": status, "findings": [], **author_trace}

    trace = {"status": "held", **author_trace, "initial": {
        "packet_digest": initial.packet_digest, "provider_text_sha256": initial.provider_text_sha256,
        "provider_json_digest": initial.provider_json_digest, "provider_text": initial.provider_text,
        "delivery": initial.receipt, "findings": findings,
    }, "findings": findings, "amendment_outcome": "not_requested"}

    async def attempt(feedback, display):
        return await _amend_once(amend, ctx, request, scope, initial, bindings, graph, feedback, display,
                                 deadline, unchanged, progress)

    first = await attempt(trace, candidate.graph_edit)
    _, current, _, compiled, review = first
    outstanding = review["findings"]
    # A completed table can expose obligations that could not be exercised before compilation.
    # Do not repeat a lost request, an identical defect, or a correction already retried by the author.
    if (review["amendment_outcome"] != "applied" or review["amendment"].get("correction")
            or not compiled or not outstanding or monotonic() >= deadline
            or scope.get("source_policy") != "operator_and_current_capabilities"
            or "outbound" not in (json.loads(initial.provider_text).get("graph_edit") or {})
            or not all(f["code"] in {"handoff_port_mismatch", "phase_signals_missing"} for f in outstanding)
            or all(f in findings for f in outstanding)):
        return first

    prior = review["amendment"]
    feedback = [*findings, *({**f, "reviewed_amendment": prior["provider_text_sha256"]} for f in outstanding)]
    retry = {"status": "held", **author_trace, "initial": trace["initial"],
             "findings": feedback, "amendment_outcome": "not_requested"}
    second = await attempt(retry, current.graph_edit)
    _, replacement, _, recompiled, revised = second
    accepted = (revised["status"] == "revised" and recompiled is not None
                and _preserves_contract(current, replacement, outstanding))
    selected = second if accepted else first
    outcome = revised["amendment_outcome"]
    selected[-1]["contract_repair"] = {
        "outcome": "held" if outcome == "applied" and not accepted else outcome,
        "findings": outstanding, "previous_amendment_sha256": prior["provider_text_sha256"],
        "replacement_sha256": revised.get("amendment", {}).get("provider_text_sha256"),
    }
    if not accepted and progress:
        await progress("checking_transitions", current.graph_edit)
    unchanged()
    return selected


def _preserves_contract(current, replacement, outstanding):
    """A clean review cannot be bought by dropping evidence or changing the experiment."""
    exclude = {"graph_edit": True, "design_basis": {"handoffs"}}
    if current.model_dump(exclude=exclude) != replacement.model_dump(exclude=exclude):
        return False
    invalid = {tuple(f["evidence"]) for f in outstanding if f["code"] == "handoff_port_mismatch"}
    links = replacement.design_basis.handoffs if replacement.design_basis else []
    for h in current.design_basis.handoffs if current.design_basis else []:
        if (h.producer, h.artifact, h.consumer) not in invalid:
            if h not in links:
                return False
        elif not any((new.producer, new.consumer, new.use) == (h.producer, h.consumer, h.use) for new in links):
            return False
    return True


async def _amend_once(amend, ctx, request, scope, initial, bindings, graph, trace, display, deadline, unchanged, progress):
    candidate = initial.candidate
    findings = trace["findings"]
    remaining = deadline - monotonic()
    if remaining <= 0 or not initial.provider_text or not callable(amend):
        return initial, candidate, bindings, graph, trace

    if progress:
        phase = "repairing_contract" if any(f.get("reviewed_amendment") for f in findings) else "authoring_graph"
        await progress(phase, display)
    unchanged()
    remaining = deadline - monotonic()
    if remaining <= 0:
        return initial, candidate, bindings, graph, trace
    try:
        revision = await amend(ctx, request=request, inputs=scope, initial=initial,
                               findings=findings, timeout_s=remaining)
    except AuthoredPlanConflict as exc:
        unchanged()
        trace["amendment_outcome"] = "invalid"
        trace["findings"] = [*findings, {"code": "amendment_invalid", "detail": str(exc),
                                        "evidence": ["received_amendment", "steps", "graph_edit"]}]
        return initial, candidate, bindings, graph, trace
    except RouteDecisionConflict as exc:
        unchanged()
        trace["amendment_outcome"] = "blocked_before_request"
        trace["findings"] = [*findings, {"code": "amendment_contract_conflict", "detail": str(exc),
                                        "evidence": ["behavioral_intent", "phase_contracts"]}]
        return initial, candidate, bindings, graph, trace
    except (ValueError, OSError, RuntimeError, HTTPError):
        unchanged()
        # A lost response does not prove that inference never ran. No automatic repeat.
        trace["amendment_outcome"] = "unconfirmed"
        trace["findings"] = [*findings, {"code": "amendment_unconfirmed",
                              "detail": "No verifiable amendment was received. The original plan remains on hold.",
                              "evidence": ["provider_receipt"]}]
        return initial, candidate, bindings, graph, trace
    unchanged()
    if (revision.base_sha256 != initial.provider_text_sha256 or revision.base_packet_digest != initial.packet_digest
            or revision.inputs_digest != fingerprint(scope) or revision.findings != tuple(findings)
            or any(revision.receipt.get(k) != initial.receipt[k] for k in ("provider", "endpoint", "model"))):
        # A foreign receipt can contain another operator's proposal; never attach its body to this review.
        trace["amendment_outcome"] = "invalid"
        trace["findings"] = [*findings, {"code": "amendment_scope_changed",
                              "detail": "The amendment does not belong to the reviewed source, scope and provider.",
                              "evidence": ["base", "provider_receipt"]}]
        return initial, candidate, bindings, graph, trace
    receipt = {
        "packet_digest": revision.packet_digest, "base_sha256": revision.base_sha256, "inputs_digest": revision.inputs_digest,
        "provider_text_sha256": revision.provider_text_sha256, "provider_json_digest": revision.provider_json_digest,
        "delivery": revision.receipt, "provider_text": revision.provider_text, "applied": False,
    }
    if revision.correction:
        receipt["correction"] = revision.correction
    trace["amendment"] = receipt
    try:
        amended = apply_amendment(initial, scope, revision)
    except ValueError as exc:
        trace["amendment_outcome"] = "invalid"
        trace["findings"] = [*findings, {"code": "amendment_invalid", "detail": str(exc)[:400],
                                         "evidence": ["base", "changes"]}]
        return initial, candidate, bindings, graph, trace

    if progress and amended.graph_edit:
        await progress("checking_transitions", amended.graph_edit)
    revised_graph, revised_bindings, outstanding = _review_attempt(amended, scope)
    if (candidate.study_id in scope["studies"] and amended.kind == "plan" and amended.study_id != candidate.study_id):
        outstanding.append({"code": "selected_evidence_changed",
                            "detail": "A correction dropped or replaced the selected historical study.",
                            "evidence": ["study_id"]})
    if (candidate.design_basis and amended.design_basis
            and candidate.design_basis.sampling_mode != amended.design_basis.sampling_mode):
        outstanding.append({"code": "sampling_strategy_changed",
                            "detail": "The proposed correction changes the sampling strategy. Confirm that change with the operator.",
                            "evidence": ["design_basis.sampling_mode"]})
    receipt.update(applied=True, merged_response_digest=fingerprint(amended.model_dump(exclude_none=True)))
    trace.update(amendment_outcome="applied", findings=outstanding,
                 status="held" if outstanding else ("clarify" if amended.kind == "clarify" else "revised"))
    return initial, amended, revised_bindings, revised_graph, trace


class OperatorEditQuestion(ValueError):
    """The pending graph stays intact until the operator resolves this ambiguity."""

    def __init__(self, text, *, evidence=None, resolution_receipt=None):
        super().__init__(text)
        self.evidence = evidence
        self.resolution_receipt = resolution_receipt


def _effective_parent(draft, author):
    verify_draft(draft)
    record = draft["inverse_design"]
    if record["author_agent"] != author or record.get("program_digest") != fingerprint(record["program"]):
        raise ValueError("This review is not the current agent's sealed graph program.")
    evidence = draft.get("knowledge_evidence") or {}
    previous = restore_effective_plan({
        "kind": "plan", "language": draft["language"], "summary": draft["summary"],
        "followup_question": record.get("followup_question"),
        "study_id": evidence.get("selected_study_id"), "evidence_ids": evidence.get("cited_source_ids", []),
        "equipment_bindings": draft.get("equipment_review", {}).get("bindings", []),
        "steps": record["proposed_itinerary"], "protocol": record["proposed_protocol"],
        "graph_edit": record["program"], "design_basis": record.get("design_basis"),
    })
    # Earlier reviews may combine an original response with a recorded amendment.
    # Only the exact effective document is a valid edit base.
    if fingerprint(previous.model_dump(exclude_none=True)) != record["response_digest"]:
        raise ValueError("The prior effective model document cannot be verified. Request a fresh design.")
    return previous


def _branch_finding(row):
    return {"code": row["code"], "detail": row["message"], "source": row["source"],
            "witness": row["witness"], "evidence": ["graph_edit", "owner.phase_contracts"]}


def _reviewed_findings(previous, scope, prior):
    compiled, _, previous_findings, _ = _inspect_attempt(previous, scope, native=False)
    if compiled is not None and prior.get("authored_graph") == compiled:
        for row in _branch_review(compiled, scope, prior):
            previous_findings.append(_branch_finding(row))
    return compiled, previous_findings


async def _operator_review(owner, ctx, request, scope, prior, timeout_s, unchanged, answer_to, recheck_science, edit_contract=None, *, controller=None, feedback_reference=None, progress=None):
    previous = _effective_parent(prior, owner.name)
    revise = getattr(owner, "revise_experiment_route", None)
    if not callable(revise):
        raise ValueError("The active orchestrator cannot revise this sealed plan.")
    if previous.study_id and previous.study_id not in scope["studies"]:
        raise ValueError("The original study is unavailable in this review. Request a fresh design.")
    compiled, previous_findings = _reviewed_findings(previous, scope, prior)
    original = build_revision_packet(request, scope, previous, prior["digest"], previous_findings, answer_to=answer_to)
    # A grounded single-table edit has a narrower scope than a campaign-level classifier hint.
    if edit_contract == FEEDBACK_EDIT and "branch_scope" in original and not feedback_reference:
        edit_contract = None
    expected_packet = fingerprint(original)
    deadline = monotonic() + timeout_s
    rejection = None
    feedback_document = None
    initial_feedback_rejection = None
    resolution = None
    try:
        if edit_contract is not None:
            if (edit_contract != FEEDBACK_EDIT or not feedback_review_codes(prior) or compiled is None
                    or compiled != prior.get("authored_graph")
                    or not set(feedback_review_codes(prior)).intersection(row.get("code") for row in previous_findings)):
                raise ValueError("The current verified control-flow review does not support this feedback revision.")
            from app.feedback_repair import review_feedback

            def check_feedback_scope():
                unchanged()
                recheck_science()

            if feedback_reference:
                from app.feedback_resolution import resolve_feedback
                old_request, old_scope, clarification = feedback_reference
                _, old_findings = _reviewed_findings(previous, old_scope, prior)
                old = build_revision_packet(old_request, old_scope, previous, prior["digest"], old_findings,
                                            answer_to={"kind":"proposal","text":prior["summary"]})
                earlier = None
                question = None
                if clarification:
                    earlier_request, earlier_scope, question = clarification
                    _, earlier_findings = _reviewed_findings(previous, earlier_scope, prior)
                    earlier = build_revision_packet(earlier_request, earlier_scope, previous, prior["digest"],
                        earlier_findings, answer_to={"kind":"proposal","text":prior["summary"]})
                result, feedback_document, packet, resolution = await resolve_feedback(
                    controller, owner, ctx, original, old, previous, scope, deadline, check_feedback_scope,
                    clarification=question, earlier=earlier, reviewed_parent=prior)
            else:
                result, feedback_document, packet, initial_feedback_rejection = await review_feedback(
                    controller, owner, ctx, original, previous, scope, prior, deadline, check_feedback_scope)
            expected_packet = fingerprint(packet)
        else:
            result = await revise(ctx, request=request, inputs=scope, previous=previous, parent_digest=prior["digest"],
                                  findings=previous_findings, timeout_s=timeout_s, answer_to=answer_to)
    except RejectedOperatorDelta as exc:
        if edit_contract is not None:
            raise ValueError("The proposed feedback cycle was rejected; the current review remains available.") from exc
        unchanged()
        recheck_science()
        remaining = deadline - monotonic()
        repair = getattr(owner, "repair_experiment_route", None)
        if remaining <= 0 or not callable(repair):
            raise ValueError(f"Operator edit remains on hold: {exc}") from exc
        requested_repair = exc.correction_packet(original)
        expected_packet = fingerprint(requested_repair)
        rejection = exc
        try:
            result = await repair(ctx, original=original, rejected=exc, previous=previous, inputs=scope, timeout_s=remaining)
        except (ValueError, RuntimeError, HTTPError, OSError) as failure:
            unchanged()
            raise ValueError(f"Previous review retained. Correction unconfirmed or invalid: {str(failure)[:160]}. "
                             f"Initial findings: {str(exc)[:160]}") from failure
    unchanged()
    if (result.request != request or result.parent_digest != prior["digest"] or result.packet_digest != expected_packet
            or result.base_digest != prior["inverse_design"]["response_digest"]
            or result.inputs_digest != fingerprint(scope)
            or result.answer_to != answer_to or result.answer_digest != fingerprint(request)
            or result.author_scope_digest != fingerprint({"request": request, "inputs": scope})):
        raise ValueError("The operator edit receipt belongs to a different review or request.")
    if rejection:
        recheck_science()
        trace = result.correction or {}
        if (trace.get("format") != correction_format(original) or trace.get("initial_packet_digest") != rejection.packet_digest or
                trace.get("initial_provider_text") != rejection.provider_text or trace.get("initial_delivery") != rejection.delivery
                or trace.get("findings") != rejection.findings or trace.get("correction_packet_digest") != expected_packet):
            raise ValueError("The correction lost its original rejection evidence.")
        if trace.get("itinerary_scope") != requested_repair["repair"].get("itinerary_scope"):
            raise ValueError("The correction is not bound to the primary author's sealed itinerary.")
        if trace["format"] == "source_indexed.v2" and (
                trace.get("operator_evidence_digest") != fingerprint(requested_repair["operator_evidence"])
                or trace.get("walk_findings") != requested_repair["repair"].get("walk_findings", [])):
            raise ValueError("The correction lost its operator evidence or graph findings.")
    elif result.correction is not None:
        raise ValueError("Unrequested correction cannot amend this review.")
    raw = read_operator_document(result.provider_text)
    if rejection and result.correction.get("disposition") == "question_only":
        question = correction_question(raw, original, result.correction["format"], result.correction)
        if (question is None or result.candidate.kind != "clarify" or question != result.candidate.summary
                or result.operations or result.goals or result.action_changes or result.removed_action_count
                or sha256(result.provider_text.encode()).hexdigest() != result.provider_text_sha256
                or fingerprint(raw) != result.provider_json_digest):
            raise ValueError("Cannot bind the question to the completed correction and its held edits.")
        raise OperatorEditQuestion(question, evidence={
            "disposition": "question_only", "parent_digest": prior["digest"], "request": request,
            "question": question, "packet_digest": expected_packet, "inputs_digest": fingerprint(scope),
            "provider_text": result.provider_text, "provider_text_sha256": result.provider_text_sha256,
            "provider_json_digest": result.provider_json_digest, "delivery": result.receipt,
            "initial_rejection": result.correction,
        })
    fmt = result.correction["format"] if rejection else edit_contract
    if feedback_document is not None:
        document = feedback_document
    else:
        effective_document = correction_edits_document(raw, result.correction) if rejection else raw
        document = canonical_edits(effective_document, grouped=rejection is not None,
                                   repair_format=fmt, original_packet=original)
    if (sha256(result.provider_text.encode()).hexdigest() != result.provider_text_sha256
            or fingerprint(raw) != result.provider_json_digest or document["changes"] != result.operations
            or document_goals(request, document, fmt) != result.goals):
        raise ValueError("The operator goals do not match the returned model edits.")
    candidate = result.candidate
    if candidate.kind == "clarify":
        raise OperatorEditQuestion(candidate.summary, resolution_receipt=(resolution or {}).get("issued_question"))
    if progress and candidate.graph_edit:
        await progress("checking_transitions", candidate.graph_edit)
    graph, bindings, findings, compiler_error = _inspect_attempt(candidate, scope)
    if "operating_notes" in original and (compiler_error is not None or graph is None):
        raise ValueError(f"The named routing edits do not compile. The previous review is intact. {compiler_error}")
    if (rejection and result.correction.get("itinerary_scope") and prior.get("authored_graph")
            and (compiler_error is not None or graph is None)):
        raise ValueError(f"The scoped correction did not compile; the current review remains available. {compiler_error}")
    edit = {"goal_link_version": 1, "answer_to": answer_to, "answer_digest": result.answer_digest, "goals": result.goals,
            "parent_digest": prior["digest"], "parent_revision": prior["revision"],
            "base_digest": result.base_digest, "inputs_digest": result.inputs_digest,
            "packet_digest": result.packet_digest, "provider_text": result.provider_text,
            "provider_text_sha256": result.provider_text_sha256, "provider_json_digest": result.provider_json_digest,
            "delivery": result.receipt, "operations": result.operations,
            "action_changes": result.action_changes, "removed_action_count": result.removed_action_count,
            "removed_by_source": result.removed_by_source}
    if feedback_document is not None:
        if compiler_error is not None or graph is None:
            raise ValueError(f"The proposed feedback cycle did not compile; the current review remains available. {compiler_error}")
        edit["feedback_replan"] = {"format": packet["format"], "packet": packet, "cycle": feedback_document["cycle"],
                                   "handoffs": feedback_document["handoffs"]}
        if resolution is not None:
            edit["feedback_replan"]["resolution"] = resolution
        if initial_feedback_rejection is not None:
            edit["feedback_replan"]["initial_rejection"] = initial_feedback_rejection
    elif rejection:
        edit["correction"] = result.correction
    elif compiler_error is not None:
        from app.operator_canvas import complete_missing_connections
        attempt = await complete_missing_connections(
            owner=owner, ctx=ctx, primary=result, previous=previous, original=original, inputs=scope,
            compiler_error=compiler_error, inspect_candidate=_inspect_attempt, deadline=deadline,
            unchanged=unchanged, recheck_science=recheck_science)
        if attempt is not None:
            trace, applied = attempt
            edit["canvas_completion"] = trace
            if applied is not None:
                candidate, bindings, graph, findings, actions, removed = applied
                edit.update(action_changes=actions, removed_by_source=removed, removed_action_count=sum(removed.values()))
            elif trace.get("reason"):
                findings.append({"code": "canvas_completion_held", "detail": trace["reason"],
                                 "evidence": ["graph_edit", "steps"]})
    review = {"status": "held" if findings else "revised", "findings": findings}
    return result, candidate, bindings, graph, review, edit


async def author(controller, message, prior, configs, context, owners, setup, trigger, unchanged, *,
                 operator_edit=False, edit_question=None, edit_contract=None, feedback_reference=None, progress=None):
    inherited = None if trigger == "new_experiment" else prior
    if inherited and not independent_review(inherited):
        message = ("이전 초안의 생성 근거를 분리할 수 없습니다. 새 실험 계획을 요청해 주세요."
                   if inherited.get("language") == "ko" else
                   "This draft used an earlier planning contract. Request a new experiment plan to start independently.")
        raise ValueError(message)
    brief = update_brief(message, inherited)
    answer_to = None
    if operator_edit:
        answer_to = {"kind": "proposal", "text": prior["summary"]}
    if operator_edit and edit_question:
        if edit_question["parent_digest"] != prior["digest"]:
            raise ValueError("The operator clarification belongs to another plan.")
        brief["clarifications"].extend(edit_question.get("prior_answers", ()))
        brief["clarifications"].append({"requested_change": edit_question["requested_change"],
                                        "question": edit_question["question"], "answer": message})
        if len(brief["clarifications"]) > 8 or len(json.dumps(brief, ensure_ascii=False).encode()) > 12000:
            raise ValueError("Consolidate the experiment requirements into a new route review.")
        answer_to = {"kind": "clarification", "text": edit_question["question"]}
    inputs, evidence = _author_inputs(controller, context, setup, _knowledge_query(message, brief))
    owner = controller._deps.agent_registry.get(controller._deps.orchestrator_agent_name)
    propose = getattr(owner, "propose_experiment_route", None)
    if not callable(propose):
        raise ValueError("The active orchestrator cannot author an experiment route.")
    parent = (inherited or {}).get("inverse_design") or {}
    previous_design = None
    if parent.get("author_agent") == owner.name and parent.get("program"):
        previous_design = {"graph_edit": parent["program"], "steps": parent.get("proposed_itinerary", []),
                           "protocol": parent.get("proposed_protocol"), "revision": prior["revision"]}
        if parent.get("design_basis"):
            previous_design["design_basis"] = parent["design_basis"]
    ctx = controller._deps.agent_context
    budget = ctx.local_route_author_timeout_s()
    timeout_s = (controller._live_gui_timeout_s(route_author_budget_s=budget)
                 if budget is not None else controller._live_gui_timeout_s())
    inputs = {**inputs, "evidence_bindings": evidence_bindings(inputs["capabilities"])}
    scope = {**inputs, "planning_brief": brief}
    if inherited:
        verify_draft(inherited)
        if not edit_contract and inherited.get("language") in ("en", "ko"):
            scope["conversation_language"] = inherited["language"]
    from agents.core.orchestrator.operating_notes import read_notes
    notes = read_notes(message) if operator_edit and not edit_question and not feedback_reference else {}
    if notes and edit_contract == FEEDBACK_EDIT:
        # A named routing table is a bounded review edit. An outstanding feedback question keeps its original contract.
        edit_contract = None
    retained = (parent.get("behavior_review") or {}).get("examples", [])
    deadline = monotonic() + timeout_s
    intent_inputs = {**scope, "editing_existing_program": bool(operator_edit and not edit_contract)}
    intent = await owner.interpret_experiment_behavior(ctx, request=message, inputs=intent_inputs, retained=retained,
                                                      timeout_s=timeout_s)
    unchanged()
    timeout_s = deadline - monotonic()
    if timeout_s <= 0:
        raise TimeoutError("The review deadline expired after interpreting the operator's requirements.")
    if operator_edit and intent["kind"] == "clarify":
        raise OperatorEditQuestion(intent["explanation"])
    compact_intent = {k: intent[k] for k in ("kind", "explanation", "examples", "edit_case_indices")}
    if progress:
        await progress("authoring_graph")
    # Recovery receipts address the exact previously issued packet. Check new obligations on the
    # recovered result without changing its historical input digest.
    if not edit_contract:
        scope = {**scope, "behavioral_intent": compact_intent}
    edit = None
    if intent["kind"] == "reconstruct_study":
        raise ValueError("A historical reference cannot author a route in this review.")
    if intent["kind"] == "clarify":
        from agents.core.orchestrator.experiment_route import ExperimentRouteProposal, InferredRoute
        candidate = InferredRoute(kind="clarify", language=intent["language"], summary=intent["explanation"], steps=[])
        # The displayed question comes directly from the attested interpretation; no graph request was made.
        result = ExperimentRouteProposal(candidate, intent["packet_digest"], intent["provider_text_sha256"],
                intent["provider_json_digest"], intent["delivery"], intent["delivery"]["model"], None)
        graph, bindings, review = None, [], {"status":"clarify", "findings":[]}
    elif operator_edit:
        previous_feedback = None
        if feedback_reference:
            def previous_scope(text):
                earlier_brief = update_brief(text, prior)
                details, _ = _author_inputs(controller, context, setup, _knowledge_query(text, earlier_brief))
                return {**details, "evidence_bindings":evidence_bindings(details["capabilities"]), "planning_brief":earlier_brief}
            clarification = None
            if edit_question:
                from app.feedback_resolution import quoted_answer
                request, earlier = quoted_answer(edit_question["requested_change"])
                if request != feedback_reference or message in (request, earlier):
                    raise ValueError("Answer the unresolved question with a distinct new decision.")
                clarification = earlier, previous_scope(earlier), edit_question
            previous_feedback = feedback_reference, previous_scope(feedback_reference), clarification
        def recheck_science():
            fresh_context = inventory(controller, include_studies=False)[1]
            verify_scope(controller, prior, fresh_context, setup)
            fresh, _ = _author_inputs(controller, fresh_context, setup, _knowledge_query(message, brief))
            fresh["evidence_bindings"] = evidence_bindings(fresh["capabilities"])
            if fingerprint(fresh) != fingerprint(inputs):
                raise ValueError("The scientific evidence changed before this correction could be admitted.")
        result, candidate, bindings, graph, review, edit = await _operator_review(
            owner, ctx, message, scope, prior, timeout_s, unchanged, answer_to, recheck_science, edit_contract,
            controller=controller, feedback_reference=previous_feedback, progress=progress)
    else:
        result, candidate, bindings, graph, review = await _review_with_author(
            propose, getattr(owner, "amend_experiment_route", None), ctx, message, scope,
            parent.get("operator_request"), previous_design, timeout_s, unchanged, progress=progress)
    if any(intent["delivery"].get(key) != result.receipt.get(key) for key in ("provider", "endpoint", "model")):
        raise ValueError("The interpretation and program came from different planning providers.")
    outcomes = exercise_examples(graph, inputs["capabilities"], intent["examples"]) if graph is not None else []
    if edit_contract:
        review["findings"].extend(behavior_findings(outcomes))
        if review["findings"]:
            review["status"] = "held"
    draft = draft_header(candidate, context, owners, prior, trigger, result.model)
    record = {"operator_request": message, "input_contract_version": 5, "study_evidence_version": 0,
              "input_digest": result.packet_digest, "inputs_digest": fingerprint(inputs),
              "response_digest": fingerprint(candidate.model_dump(exclude_none=True)),
              "provider_json_digest": result.provider_json_digest, "provider_text_sha256": result.provider_text_sha256,
              "author_agent": owner.name, "method": "from_capabilities",
              "activation_digest": activation_digest(controller, owners), "structured_review": review,
              "behavior_review": {**intent, "outcomes": outcomes, "evaluated_graph_digest": fingerprint(graph) if graph else None}}
    if intent["kind"] == "clarify":
        record["response_composition"] = "interpreted_question"
    elif edit:
        # Provider text is the author's delta. response_digest addresses the complete effective plan.
        record.update(response_composition="operator_edit", operator_edit=edit)
    elif review.get("amendment", {}).get("applied"):
        # Provider hashes identify the original full document; the effective plan also includes the attested edits.
        record["response_composition"] = "original_with_amendment"
    if candidate.followup_question is not None:
        record["followup_question"] = candidate.followup_question
    if candidate.design_basis is not None:
        record["design_basis"] = candidate.design_basis.model_dump()
        sampling = sampling_evidence(scope, candidate.model_dump(exclude_none=True))
        if sampling is not None:
            record["sampling_evidence"] = sampling
    supplied = {row["source_id"] for row in evidence["sources"]}
    cited = list(dict.fromkeys(key for key in candidate.evidence_ids if key in supplied))
    selected = candidate.study_id if candidate.study_id in inputs["studies"] else None
    draft.update(inverse_design=record, delivery=result.receipt, planning_brief=brief,
                 environment=environment_digest(context, selected),
                 knowledge_evidence={**evidence, "cited_source_ids": cited, "selected_study_id": selected},
                 equipment_review={"mode": inputs["equipment"]["mode"], "bindings": bindings,
                                   "verified_connection_count": sum(row["connection"] == "connected"
                                                                      for row in inputs["equipment"]["devices"])})
    if candidate.kind == "clarify":
        record["status"] = "clarify"
        if review["findings"]:
            draft["protocol_holds"] = [row["detail"] for row in review["findings"]]
        return draft

    if selected:
        reference = context["study_references"].get(selected)
        if not reference:
            raise ValueError("The selected study reference is unknown or unavailable.")
        draft["study_reference"] = reference
    record["program"] = candidate.graph_edit.model_dump(exclude_none=True)
    record["proposed_protocol"] = candidate.protocol.model_dump(exclude_none=True)
    record["proposed_itinerary"] = [s.model_dump(exclude_none=True) for s in candidate.steps]
    if graph is None:
        draft["kind"] = "unmatched"
    else:
        draft["authored_graph"] = graph
        try:
            _scientific_review(candidate, graph, configs, context, draft, setup, inputs, controller._deps.agent_registry)
        except ValueError as exc:
            draft["protocol_holds"] = [str(exc)[:400]]
        branches = _branch_review(graph, inputs, draft)
        if branches:
            draft["branch_review_findings"] = branches
            draft.setdefault("protocol_holds", []).extend(
                f"{row['source']}: {row['message']}" if row["source"] else row["message"] for row in branches)
    if review["findings"]:
        holds = draft.setdefault("protocol_holds", [])
        holds.extend(row["detail"] for row in review["findings"] if row["detail"] not in holds
                     and f"{row.get('source', '')}: {row['detail']}" not in holds)

    authored_digest = fingerprint(record["program"])
    # Historical alignment is computed offline from the final proposal, never supplied as revision feedback.
    reference = draft.get("study_reference")
    try:
        comparison = compare_proposal(candidate.graph_edit, configs,
                                      reference_id=reference["replay_choice"]["source_graph"]["id"] if reference else None,
                                      itinerary=[s.stage for s in candidate.steps], require_predicates=True)
    except ValueError as exc:
        comparison = {"status": "unavailable", "comparison_error": str(exc)[:400],
                      "program_digest": fingerprint(record["program"])}
    if comparison["program_digest"] != authored_digest:
        raise ValueError("The comparison does not belong to the frozen authored program.")
    record.update(comparison)
    return draft
