"""Read and reconstruct the sealed graph edit without modifying the runtime graph store."""
import json
from hashlib import sha256

from fastapi import HTTPException
from app import planning_recovery
from graphs import review_catalog
from graphs.agent_edits import AddNode, GraphEditProgram, materialize
from orchestrator.approval_binding import fingerprint, graph_config_digest


def native_document(controller, configs, graph_id, program):
    base = configs.get(graph_id)
    if base is None:
        raise ValueError("The requested graph template is not installed.")
    return materialize(base, program, catalog=configs, agent_names=controller._deps.agent_registry.names(),
                       module_ids=review_catalog.module_ids(controller._paths.runtime_root / "graphs/modules"))


def reviewed_runtime_contract(active, configs, draft):
    """Identify the active contract already compared with this sealed proposal."""
    if active is None or active.id not in configs:
        return None
    comparisons = draft["inverse_design"].get("comparisons", ())
    rows = [row for row in comparisons if row.get("graph_id") == active.id]
    if len(rows) != 1:
        return None
    digest = graph_config_digest(active)
    if (rows[0].get("base_digest") != digest or rows[0].get("graph_version") != active.version
            or graph_config_digest(configs[active.id]) != digest):
        raise ValueError("The active runtime contract has changed since this route review.")
    # Even a divergent proposal may be inspected against its original comparison context.
    # This reference grants no authority to replace a transition or execute a device action.
    ref = {"graph_id": active.id, "version": active.version, "base_digest": digest,
           "draft_digest": draft["digest"]}
    record = draft["inverse_design"]
    reconstruction = record.get("study_reconstruction")
    if reconstruction and reconstruction.get("matched") and reconstruction["base_digest"] == digest:
        row = rows[0]
        if (not row["exact"] or not row["logical_contract"]["exact"] or not reconstruction["all_ports_in_order"]
                or draft["authored_graph"]["program_digest"] != draft["inverse_design"]["program_digest"]):
            raise ValueError("The complete native contract cannot be bound to the authored program.")
        ref["whole_study_match"] = {"program_digest": draft["inverse_design"]["program_digest"],
                                    "study_id": reconstruction["study_id"], "logical_edges": row["logical_contract"]["expected"],
                                    "native_nodes": len(active.nodes), "native_edges": len(active.edges)}
    elif (record.get("input_contract_version") == 5 and record.get("graph_id") == active.id
          and rows[0]["exact"] and rows[0]["logical_contract"]["exact"]):
        # Display-only comparison of the sealed program. The author never sees the reference ports.
        from app.study_reconstruction import contract_difference
        program = GraphEditProgram.model_validate(record["program"])
        seal = fingerprint(program.model_dump(exclude_none=True))
        if seal != record["program_digest"] or seal != (draft.get("authored_graph") or {}).get("program_digest"):
            raise ValueError("The displayed route differs from the frozen author response.")
        if not contract_difference(program, active):
            ref["whole_study_match"] = {"program_digest": seal, "logical_edges": rows[0]["logical_contract"]["expected"],
                                        "native_nodes": len(active.nodes), "native_edges": len(active.edges)}
    return ref


def scientific_review_display(draft):
    record = draft["inverse_design"]
    review = record.get("structured_review") or {}
    holds = [*(draft.get("objective_holds") or ()), *(draft.get("protocol_holds") or ())]
    if not review and not holds:
        return {}
    initial = review.get("initial") or {}
    # A failed correction can leave the first proposal current. Count returned
    # designs by request identity, even when a second response repeats the first.
    revised = bool(initial and initial["packet_digest"] != record["input_digest"])
    endpoints = record.get("proposed_protocol", {}).get("endpoints", [])
    resolved = {row["metric"]: row for row in (draft.get("protocol") or {}).get("endpoints", ())}
    displayed = []
    for endpoint in endpoints:
        item = {key: endpoint.get(key) for key in ("metric", "unit", "method")}
        current = resolved.get(endpoint["metric"], {})
        if current.get("binding") == "registered_study_measurement":
            item.update({key: current[key] for key in ("binding", "evidence_status", "reference_material", "study_id",
                                                       "study_sha256", "parameters", "requires")})
        displayed.append(item)
    extra = {}
    if "branch_review_findings" in draft:
        extra["branch_findings"] = draft["branch_review_findings"]
    if outcome := review.get("amendment_outcome"):
        changes = []
        patch = review.get("amendment") or {}
        if outcome == "applied" and patch.get("applied") is True:
            # The raw amendment is sealed in the journal; expose the typed edit names
            # and original indices here, without copying its free-text values into the UI.
            changes = [{k: edit[k] for k in ("op", "index") if k in edit}
                       for edit in json.loads(patch["provider_text"])["changes"]]
        extra["amendment"] = {"outcome": outcome, "operations": changes}
    behavior = record.get("behavior_review") or {}
    findings = [finding["detail"] for finding in review.get("findings", ())]
    # A validated graph may still lack experimental inputs required by route review.
    return {"scientific_review": {
        "status": "held" if holds else review["status"],
        "response_count": (2 if revised and not extra else 1) if review else None, **extra,
        "initial_findings": [finding["detail"] for finding in initial.get("findings", [])],
        "findings": list(dict.fromkeys([*findings, *holds])),
        "endpoints": displayed,
        **({"behavior_examples": behavior["outcomes"]} if behavior.get("outcomes") else {}),
        "design_basis": record.get("design_basis"),
    }}


def operator_revision_display(draft, inputs=None, *, controller=None):
    """Project only the verified parent and action provenance needed by the native Inspector."""
    record = draft["inverse_design"]
    if record.get("response_composition") != "operator_edit":
        if draft.get("trigger") == "initial_request" and draft["revision"] == 1 and not draft.get("parent_digest"):
            return {"draft_origin": "initial_request"}
        return {}
    edit = record["operator_edit"]
    if (draft.get("trigger") != "operator_revision" or edit["parent_digest"] != draft["parent_digest"]
            or edit["parent_revision"] + 1 != draft["revision"]
            or len(edit["action_changes"]) != len(record["program"]["actions"])):
        raise ValueError("The operator revision no longer matches its reviewed parent or actions.")
    projection = {
        "parent_revision": edit["parent_revision"], "parent_digest": edit["parent_digest"],
        "request": record["operator_request"], "action_changes": edit["action_changes"],
        "removed_by_source": edit["removed_by_source"],
    }
    # Older operator receipts predate attribution of individual edits to an answer.
    if "goal_link_version" in edit:
        if type(edit["goal_link_version"]) is not int or edit["goal_link_version"] != 1:
            raise ValueError("Unsupported operator goal evidence format.")
        if edit["answer_digest"] != fingerprint(record["operator_request"]):
            raise ValueError("The edit goals belong to another operator answer.")
        projection.update(goal_link_version=1, answer_to=edit["answer_to"], answer_digest=edit["answer_digest"],
                          goals=edit["goals"],
                          operations=[{k: op[k] for k in ("op", "source", "stage", "field") if k in op}
                                      for op in edit["operations"]])
        if trace := edit.get("correction"):
            from agents.core.orchestrator.operator_revision import canonical_edits, correction_edits_document, document_goals, read_operator_document
            original = trace["initial_provider_text"]
            raw = read_operator_document(edit["provider_text"])
            source_scope = {"owners": inputs["capabilities"], "roles": inputs["roles"],
                            "request": record["operator_request"]} if inputs is not None else None
            effective = correction_edits_document(raw, trace)
            resolved = canonical_edits(effective, grouped=True, repair_format=trace.get("format"), original_packet=source_scope)
            if (sha256(original.encode()).hexdigest() != trace["initial_provider_text_sha256"]
                    or fingerprint(read_operator_document(original)) != trace["initial_provider_json_digest"]
                    or sha256(edit["provider_text"].encode()).hexdigest() != edit["provider_text_sha256"]
                    or fingerprint(raw) != edit["provider_json_digest"] or resolved["changes"] != edit["operations"]
                    or document_goals(record["operator_request"], resolved, trace.get("format")) != edit["goals"]
                    or trace["correction_packet_digest"] != edit["packet_digest"]):
                raise ValueError("The grouped correction does not match the sealed model responses.")
            findings = trace["findings"]
            if trace.get("format") == "source_indexed.v2":
                from agents.core.orchestrator.indexed_repair import operator_spans
                if trace.get("operator_evidence_digest") != fingerprint(operator_spans(record["operator_request"])):
                    raise ValueError("The source evidence changed since this review.")
                findings = [*findings, *trace["walk_findings"]]
            projection["correction"] = {"attempts": 1, "initial_findings": findings,
                                        "initial_response_sha256": trace["initial_provider_text_sha256"]}
            if "itinerary_scope" in trace:
                projection["correction"]["itinerary_scope"] = trace["itinerary_scope"]
    if "feedback_replan" in edit:
        from agents.core.orchestrator.decision import FEEDBACK_EDIT
        from agents.core.orchestrator.feedback_replan import feedback_delta
        from agents.core.orchestrator.operator_revision import document_goals, read_operator_document
        trace = edit["feedback_replan"]
        packet = trace["packet"]
        raw = read_operator_document(edit["provider_text"])
        formats = {FEEDBACK_EDIT: "replan_experiment_feedback", "feedback_segments.v2": "repair_experiment_feedback",
                   "feedback_resolution.v1": "resolve_feedback_decisions"}
        fmt = trace.get("format")
        if (fmt not in formats or packet.get("format") != fmt
                or packet.get("operation") != formats[fmt] or "canvas_completion" in edit
                or "correction" in edit or packet.get("base") != {"parent_digest": edit["parent_digest"],
                    "effective_digest": edit["base_digest"], "inputs_digest": edit["inputs_digest"],
                    "request_digest": edit["answer_digest"]}
                or packet.get("answer_to") != edit["answer_to"] or packet.get("request") != record["operator_request"]
                or edit["delivery"] != draft["delivery"] or not edit["delivery"].get("response_id")
                or fingerprint(packet) != edit["packet_digest"]
                or sha256(edit["provider_text"].encode()).hexdigest() != edit["provider_text_sha256"]
                or fingerprint(raw) != edit["provider_json_digest"]):
            raise ValueError("The feedback review no longer matches the scoped request and provider receipt.")
        if fmt == FEEDBACK_EDIT:
            if "initial_rejection" in trace:
                raise ValueError("An original feedback proposal cannot contain a correction receipt.")
            resolved = feedback_delta(packet, raw)
        elif fmt == "feedback_resolution.v1":
            from app.feedback_resolution import verify_resolution
            resolved = verify_resolution(controller, packet, trace["resolution"], raw, delivery=edit["delivery"])
        else:
            from app.feedback_repair import verify_repaired
            resolved = verify_repaired(trace, raw, edit["delivery"])
        if (resolved["kind"] != "revise" or resolved["changes"] != edit["operations"]
                or resolved["cycle"] != trace["cycle"] or resolved["handoffs"] != trace["handoffs"]
                or document_goals(packet["request"], resolved, FEEDBACK_EDIT) != edit["goals"]):
            raise ValueError("The stored feedback cycle or phase handoff differs from the authored selection.")
        projection["feedback_replan"] = {"format": fmt, "packet_digest": edit["packet_digest"],
                                          "cycle": trace["cycle"], "handoffs": trace["handoffs"]}
        if fmt == "feedback_resolution.v1":
            info = trace["resolution"]
            projection["feedback_replan"]["resolution"] = {k:info[k] for k in
                ("prior_packet_digest","prior_provider_text_sha256","initial_provider_text_sha256",
                 "question_provider_text_sha256","wire_digest") if k in info}
            if "phase_repair" in info:
                source = info["phase_repair"]
                projection["feedback_replan"]["resolution"]["phase_repair"] = {
                    k:source[k] for k in ("packet_digest","provider_text_sha256","provider_json_digest")}
                projection["feedback_replan"]["resolution"]["phase_repair"]["delivery"] = {
                    k:source["delivery"][k] for k in ("provider","model","response_id")}
        if fmt == "feedback_segments.v2":
            rejection = trace["initial_rejection"]
            projection["feedback_replan"]["initial_rejection"] = {
                "packet_digest": rejection["packet_digest"], "provider_text_sha256": rejection["provider_text_sha256"],
                "findings": rejection["findings"]}
    if edit.get("canvas_completion"):
        from app.operator_canvas import canvas_display
        projection["canvas_completion"] = canvas_display(draft, edit)
    if edit.get("goal_link_version") == 1 and edit["answer_to"]["kind"] == "proposal":
        from agents.core.orchestrator.operating_notes import decision_clauses
        try:
            clauses = decision_clauses(record["operator_request"], edit["operations"], record["program"]["actions"])
        except ValueError:
            # Free-form historical turns can include bracketed text unrelated to a routing sheet.
            clauses = {}
        if clauses:
            projection["decision_clauses"] = clauses
    return {"draft_origin": "operator_edit", "operator_revision": projection}


def _held_program(draft):
    record = draft.get("inverse_design") or {}
    if not isinstance(record, dict):
        raise ValueError("Invalid route author record.")
    review = record.get("structured_review") or {}
    if not isinstance(review, dict):
        raise ValueError("Invalid structured review record.")
    if draft.get("kind") != "unmatched" or review.get("status") != "held" or not record.get("program"):
        return False
    findings, holds = review.get("findings"), draft.get("protocol_holds")
    if (not isinstance(findings, list) or not all(isinstance(item, dict) for item in findings)
            or not isinstance(holds, list) or not holds or not all(isinstance(hold, str) and hold.strip() for hold in holds)):
        raise ValueError("The held proposal has incomplete validation evidence.")
    return any(item.get("code") == "invalid_graph" for item in findings)


def _uncompiled_document(record, inputs):
    program = GraphEditProgram.model_validate(record["program"])
    digest = fingerprint(program.model_dump(exclude_none=True))
    if digest != record.get("program_digest") or digest != fingerprint(record["program"]):
        raise ValueError("The proposed connections no longer match the sealed editing program.")
    fixed = {stage: role for role, stage in inputs["roles"].items()}
    capabilities = inputs["capabilities"]
    nodes, edges = {}, []
    for action in program.actions:
        if isinstance(action, AddNode):
            if action.stage in fixed or action.stage in nodes or action.stage not in capabilities:
                raise ValueError("The proposal contains an unknown or ambiguous stage.")
            nodes[action.stage] = {"id": action.stage, "role": "capability", "purpose": action.purpose}
        else:
            edges.append(action.model_dump(exclude={"op"}, exclude_none=True))
    itinerary = [step["stage"] for step in record["proposed_itinerary"]]
    if not nodes or not edges or not 1 <= len(itinerary) <= 32:
        raise ValueError("There is no identifiable proposed graph to inspect.")
    for stage in [*(name for edge in edges for name in (edge["source"], edge["target"])), *itinerary]:
        if stage in fixed:
            nodes.setdefault(stage, {"id": stage, "role": fixed[stage]})
        elif stage not in nodes:
            raise ValueError("A proposed connection or step references an undeclared stage.")
    return {"schema_version": "agent_route_uncompiled.v1", "title": program.title, "program_digest": digest,
            "nodes": list(nodes.values()), "edges": edges, "itinerary": itinerary, "execution_enabled": False}


def editor_view(controller, session_id, route_review):
    from app.route_authoring import environment_digest, inventory, verify_draft
    from app.route_conversation import current

    if controller._planning_session_id is None:
        controller.restore_live_research(session_id)
    if (session_id != controller._planning_session_id or not planning_recovery._idle_for_research(controller)):
        raise HTTPException(409, "This editor review is outside the current idle planning session.")
    activity = getattr(controller, "_route_design_activity", None)
    scope = (controller._state.run_id, session_id)
    if activity and activity[0] == scope:
        if route_review == "pending":
            return 202, {"status": activity[1], "session_id": session_id}
        raise HTTPException(409, "A new route revision is being prepared.")
    draft = current(controller._planning_pending_request())
    if draft is None:
        if route_review == "pending":
            return 202, {"status": "waiting", "session_id": session_id}
        raise HTTPException(409, "This plan has no current agent-authored editor actions.")
    try:
        verify_draft(draft)
        if ((draft["run_id"], draft["session_id"]) != scope
                or route_review not in ("pending", draft["digest"])):
            raise ValueError("This route review has been superseded or belongs to another session.")
        held = _held_program(draft)
        if not (held or draft.get("ide_edit") or draft.get("authored_graph")):
            if route_review == "pending":
                return 202, {"status": "waiting", "session_id": session_id}
            raise ValueError("This plan has no current agent-authored editor actions.")
        configs, environment, _ = inventory(controller)
        if draft.get("inverse_design"):
            from app.inverse_route import verify_scope
            from app.planning_dialogue import dialogue_for
            inputs = verify_scope(controller, draft, environment, dialogue_for(controller).values())
        selected_study = (draft.get("study_reference") or {}).get("study_id")
        if (draft["environment"] != environment_digest(environment, selected_study)
                or controller._setup_store().revision() != draft["setup_revision"]):
            raise ValueError("The graph, setup or capabilities changed. Request a revised plan in Live.")
        if draft.get("authored_graph") or held:
            record = draft["inverse_design"]
            if (record["author_agent"] != controller._deps.orchestrator_agent_name
                    or record["author_agent"] not in controller._deps.agent_registry.active_names()):
                raise ValueError("The creating agent no longer owns this review.")
            reference = reviewed_runtime_contract(controller._active_graph_config(), configs, draft)
            if held:
                if not reference or draft.get("authored_graph"):
                    raise ValueError("A held proposal needs one unambiguous native review contract.")
                document = {"compilation_status": "held", "uncompiled_graph": _uncompiled_document(record, inputs),
                            "holds": draft["protocol_holds"]}
            else:
                graph = draft["authored_graph"]
                if graph["execution_enabled"] is not False or graph["program_digest"] != fingerprint(record["program"]):
                    raise ValueError("The authored graph no longer matches the reviewed actions.")
                document = {"compilation_status": "compiled", "authored_graph": graph}
                from app.inverse_route import _effective_parent
                from graphs.authored_binding import materialize_review
                try:
                    base = controller._active_graph_config()
                    if base is None:
                        raise ValueError("There is no current installed runtime handler contract.")
                    candidate = _effective_parent(draft, record["author_agent"])
                    document["native_binding"] = materialize_review(
                        base, candidate, inputs, review_digest=draft["digest"],
                        agent_names=controller._deps.agent_registry.names(),
                        module_ids=review_catalog.module_ids(controller._paths.runtime_root / "graphs/modules"))
                except (ValueError, KeyError, TypeError) as exc:
                    document["native_binding"] = {"status": "held", "execution_enabled": False,
                                                   "reason": str(exc)[:400]}

            return 200, {"draft_digest": draft["digest"], "revision": draft["revision"], "session_id": session_id,
                         "review_contract": reference,
                         "stale": False, **document, "actions": record["program"]["actions"],
                         "author_agent": record["author_agent"], "model": draft["model"],
                         **scientific_review_display(draft), **operator_revision_display(draft, inputs, controller=controller)}
        edit = draft["ide_edit"]
        if edit["base_graph_id"] not in configs or graph_config_digest(configs[edit["base_graph_id"]]) != edit["base_digest"]:
            raise ValueError("The installed editor template changed.")
        program = {"title": edit["title"], "actions": edit["actions"]}
        document = native_document(controller, configs, edit["base_graph_id"], program)
        if document["graph_digest"] != edit["graph_digest"]:
            raise ValueError("The installed graph contracts no longer reproduce this draft.")
    except (ValueError, KeyError, TypeError, RuntimeError) as exc:
        raise HTTPException(409, str(exc)[:300]) from None
    document.update(title=edit["title"], model=edit.get("model"))
    return 200, {"draft_digest": draft["digest"], "revision": draft["revision"], "session_id": session_id,
                 "stale": False, "ide_edit": document}
