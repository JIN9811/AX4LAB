"""Use the existing idle Live session, transcript and checkpoint for route design."""
import json
from uuid import uuid4

from app import planning_recovery
from app.planning_dialogue import dialogue_for
from app.route_authoring import Proposal, build_draft, environment_digest, environment_evidence, inventory, verify_draft
from graphs.agent_edits import GraphEditProgram
from orchestrator.approval_binding import fingerprint


def planning_reference(reference):
    """Expose protocol inputs to the planner without disclosing historic outcomes or source files."""
    history = reference["history"]
    measurement = history["historical_observation"]
    graph = reference["replay_choice"]["source_graph"]
    return {
        "study_id": reference["study_id"], "title": reference["title"], "method": reference["method"],
        "graph_id": graph["id"], "graph_version": graph["version"],
        "geometry": history["case"], "specimen_dimensions_mm": history["specimen_dimensions_mm"],
        "parameter_bounds_mm": history["parameter_bounds_mm"], "unreported": history["not_reported"],
        "endpoint": {"metric": measurement["metric_id"].lower(), "unit": measurement["unit"],
                     "stage": "analysis", "mass_source": measurement["mass_source"],
                     "compression_window_mm": measurement["compression_window_mm"]},
    }


def current(pending):
    if (pending or {}).get("purpose") != "route_design":
        return None
    return pending["request"]["draft"]


def projection(controller, state):
    activity = getattr(controller, "_route_design_activity", None)
    owner = (controller._state.run_id, controller._planning_session_id)
    if activity and activity[0] == owner:
        state["route_design_activity"] = activity[1]
    draft = current(state["pending_request"])
    if draft:
        try:
            verify_draft(draft)
            availability = environment_evidence(controller, draft["owner_names"])
            state["route_design_stale"] = (draft["availability_digest"] != fingerprint(availability)
                                          or draft["setup_revision"] != state["setup"]["revision"])
        except (ValueError, KeyError, TypeError):
            state["route_design_stale"] = True


async def turn(controller, message, intent, scope):
    c = controller
    dialogue = dialogue_for(c)
    pending = dialogue.pending
    prior = current(pending)
    session = c._planning_session_id
    owner = (c._state.run_id, session)
    published_digest = None

    def unchanged():
        if scope != c._planning_intake_scope():
            raise ValueError("The conversation or pending review changed. Reopen the current plan.")

    async def progress(phase):
        c._route_design_activity = (owner, phase)
        # Transient work must not append to the approval/restart journal before the turn commits.
        await c._broadcast_event({"type": "route_design_progress", "event_type": "route_design_progress",
                                  "run_id": owner[0], "payload": {"status": phase, "session_id": session}})

    try:
        unchanged()
        if (not planning_recovery._idle_for_research(c) or (scope["pending"] and scope["pending"]["kind"] != "conversation")
                or dialogue.test_policy or dialogue.test_bo_defaults):
            raise ValueError("Route design requires an idle research conversation.")
        if prior:
            verify_draft(prior)
            if (prior["run_id"], prior["session_id"]) != owner:
                raise ValueError("This experiment route belongs to another session.")
        configs, context, owners = inventory(c)
        revision = c._setup_store().revision()
        prior_study = ((prior or {}).get("study_reference") or {}).get("study_id")
        stale = prior and (prior["environment"] != environment_digest(context, prior_study)
                           or prior["setup_revision"] != revision)
        if intent == "discard_route_draft" and prior:
            if not planning_recovery.start_turn(dialogue):
                raise ValueError("Cannot discard a route outside its recoverable session.")
            c._record_planning_message({"role": "operator", "content": message, "conversation_input": True})
            answer = "경로 초안을 닫았습니다." if dialogue.language != "en" else "Route draft closed."
            await c._append_planning_message({"role": "orchestrator", "content": answer, "ok": True})
            dialogue.pending = None
            try:
                planning_recovery.finish_turn(dialogue, consumed=False)
            except Exception:
                dialogue.pending = pending
                raise
            return {"ok": True, "message": answer, "status": "route_design_closed", "session": c.planning_snapshot()}
        if intent == "confirm_pending" and not stale:
            if not prior or prior["kind"] != "plan":
                raise ValueError("Clarify the requested experiment before confirming a route draft.")
            if prior.get("objective_holds"):
                raise ValueError("The route does not yet satisfy the active measurement objective.")
            if prior.get("protocol_holds"):
                raise ValueError("Resolve the measurement protocol holds before confirming this revision.")
            if pending["request"].get("reviewed_digest") == prior["digest"]:
                return {"ok": True, "status": "route_design_reviewed", "session": c.planning_snapshot()}
            draft = prior
            answer = ("이 버전의 계획을 확인했습니다. 장비 실행 승인은 별도입니다." if prior["language"] == "ko"
                      else "Plan revision reviewed. Execution requires separate approval.")
            reviewed = True
        else:
            trigger = "environment_changed" if stale else "operator_revision" if prior else "initial_request"
            for attempt in range(2):
                references = {key: planning_reference(ref) for key, ref in context["study_references"].items()}
                previous = prior
                if prior and prior.get("study_reference"):
                    previous = {**prior, "study_reference": planning_reference(prior["study_reference"])}
                await progress("awaiting_model")
                packet = {"operation": "author_experiment_route", "request": message, "reason": trigger,
                          "conversation": c._planning_memory_context(limit=8, max_chars=400),
                          "setup": dialogue.values(), "previous": previous,
                          "catalog": {**context, "study_references": references},
                          "policy": "Design the requested experiment or propose a feasible alternative given the equipment reports. "
                                    "Answer in the operator's language. Return one JSON object. For a plan choose an installed graph and author "
                                    "the intended path from the registered initial stage to a successful terminal. Use the selected template's editor palette. "
                                    "For editable_path, retain prerequisite order and supply the optional reporting stages that serve this experiment. "
                                    "For retained_topology, preserve every installed guard and connection. You may include graph_edit with explicit "
                                    "add_node and connect actions in application order or leave graph_edit null for the editor design pass. Describe the "
                                    "experimental purpose of each step. Include a protocol grounded in the operator's research question: factors, "
                                    "comparison or single-condition rationale, endpoints with metric, unit and collecting or analysis stage, "
                                    "sampling, replicates per condition when known, and limitations. Use exact registered metric IDs and units "
                                    "when they match the requested measurement, or explicitly describe the unavailable measurement. "
                                    "For a request to revisit a previous study, select its study_id only if its registered conditions "
                                    "match. Use that source's bounds, endpoint, mass method and graph version. Historical "
                                    "observations do not establish current device readiness or replicates per condition. For an "
                                    "ambiguous reference or a conflicting requested method, ask which study or new protocol is intended. "
                                    "For unrelated experiments leave study_id null. "
                                    "Do not invent a device report, numeric acceptance target, replicate count, or calibration. "
                                    "Conditional edges are expectations, never forced outcomes. "
                                    "Device-health strings are contextual signals, never proof that a device or operation is ready. Use only matching owner-reported operation IDs; an absent report means unknown. Busy, unavailable, stale "
                                    "and unknown devices are not ready. If the environment changed, explain what changed and preserve the goal, "
                                    "or identify a different experiment as an alternative for review. If nothing is supported or more input "
                                    "is needed, use clarify, graph_id null and no steps. Never claim execution, measurements, or approval.",
                          "response_schema": Proposal.model_json_schema()}
                response, _ = await c._complete_live_planning_prompt(prompt=json.dumps(packet, ensure_ascii=False))
                unchanged()
                if len(response.text) > 24000:
                    raise ValueError("The model's proposed route exceeds the review limit.")
                raw = json.loads(response.text)
                proposal = Proposal.model_validate(raw)
                if proposal.study_id and proposal.study_id not in references:
                    raise ValueError("The proposed study reference is unavailable.")
                editor_reply = response
                if proposal.kind == "plan" and proposal.graph_edit is None:
                    selected = next((g for g in context["graphs"] if g["id"] == proposal.graph_id), None)
                    if selected is None:
                        raise ValueError("The proposed editor template is not installed.")
                    await progress("authoring_graph")
                    packet = {"operation": "author_ide_graph", "request": message,
                              "experiment": proposal.model_dump(exclude={"graph_edit"}, exclude_none=True),
                              "editor_palette": selected["editor"], "owner_reports": context["owner_reports"],
                              **({"study_reference": references[proposal.study_id]}
                                 if proposal.study_id else {}),
                              "previous_actions": (prior or {}).get("ide_edit", {}).get("actions", []),
                              "instruction": "Act as the graph designer. Choose nodes and connections for the experiment using "
                                  "the supplied editor palette. Return title and actions as JSON. Add each required editable "
                                  "stage and only useful optional stages before connecting them. Fixed stages already exist. "
                                  "Connect every nonterminal default stage exactly once. In retained_topology preserve the "
                                  "defaults. For editable_path retain scientific prerequisites; justify each edge in the user's language. "
                                  "A plan is a draft and cannot start any experiment.",
                              "response_schema": GraphEditProgram.model_json_schema()}
                    editor_reply, _ = await c._complete_live_planning_prompt(prompt=json.dumps(packet, ensure_ascii=False))
                    unchanged()
                    if len(editor_reply.text) > 24000:
                        raise ValueError("The structural edit exceeds the review limit.")
                    raw["graph_edit"] = GraphEditProgram.model_validate_json(editor_reply.text).model_dump(exclude_none=True)
                refreshed_configs, refreshed_context, refreshed_owners = inventory(c)
                if environment_digest(refreshed_context, proposal.study_id) != environment_digest(context, proposal.study_id):
                    if attempt or refreshed_context["objective"] != context["objective"]:
                        raise ValueError("The environment or objective is still changing. Request a fresh review.")
                    configs, context, owners = refreshed_configs, refreshed_context, refreshed_owners
                    trigger = "environment_changed"
                    continue
                await progress("checking_transitions")
                receipt = (getattr(response, "raw", None) or {}).get("ax4lab_delivery", {})
                draft = build_draft(c, raw, configs, context, owners, prior, trigger,
                                    receipt.get("model") or response.model)
                if draft.get("ide_edit"):
                    edit_receipt = (getattr(editor_reply, "raw", None) or {}).get("ax4lab_delivery", {})
                    draft["ide_edit"]["model"] = edit_receipt.get("model") or editor_reply.model
                if receipt:
                    draft["delivery"] = {key: receipt[key] for key in ("provider", "endpoint", "model")
                                         if isinstance(receipt.get(key), str)}
                break
            draft["run_id"], draft["session_id"] = owner
            draft["setup_revision"] = revision
            draft["digest"] = fingerprint({k: v for k, v in draft.items() if k != "digest"})
            answer, reviewed = draft["summary"], False
        unchanged()
        selected_study = (draft.get("study_reference") or {}).get("study_id")
        if environment_digest(inventory(c)[1], selected_study) != draft["environment"]:
            raise ValueError("Equipment reports or the graph catalog changed while planning. Request a new draft.")
        persist = planning_recovery.start_turn(dialogue)
        if not persist:
            raise ValueError("A recoverable idle Live session is required for route review.")
        c._record_planning_message({"role": "operator", "content": message, "conversation_input": True})
        await c._append_planning_message({"role": "orchestrator", "content": answer, "ok": True,
                                          "route_design_digest": draft["digest"]})
        unchanged()
        if environment_digest(inventory(c)[1], selected_study) != draft["environment"]:
            raise ValueError("The planning environment changed before the review was saved.")
        dialogue.language = draft["language"]
        dialogue.pending = {"kind": "conversation", "purpose": "route_design",
                            "pending_id": pending["pending_id"] if reviewed else str(uuid4()),
                            "description": answer, "request": {"draft": draft,
                            **({"reviewed_digest": draft["digest"]} if reviewed else {})}}
        try:
            await c.emit_runtime_event(event_type="route_design_recorded", message="Experiment route review recorded.",
                                       payload={"status": "reviewed" if reviewed else "proposed", "session_id": session,
                                                "revision": draft["revision"], "digest": draft["digest"]})
            planning_recovery.finish_turn(dialogue, consumed=False)
        except Exception:
            dialogue.pending = pending
            raise
        published_digest = draft["digest"]
        status = "route_design_reviewed" if reviewed else "route_design_proposed"
    except (OSError, RuntimeError, TypeError, ValueError, KeyError) as exc:
        c._route_design_activity = None
        return {"ok": False, "message": str(exc)[:400], "session": c.planning_snapshot()}
    finally:
        c._route_design_activity = None
        await c._broadcast_event({"type":"route_design_progress", "event_type":"route_design_progress",
                                  "run_id": owner[0], "payload": {"status": "finished", "session_id": session,
                                                                  "digest": published_digest}})
    return {"ok": True, "status": status, "message": answer, "session": c.planning_snapshot()}
