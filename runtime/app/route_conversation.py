"""Use the existing idle Live session, transcript and checkpoint for route design."""
import json
from time import monotonic
from uuid import uuid4

from agents.base_agent import live_route
from agents.core.orchestrator.decision_completion import DecisionHold
from app import inverse_route, operator_question_evidence, planning_recovery
from app.planning_dialogue import dialogue_for
from app.route_authoring import environment_digest, environment_evidence, inventory, verify_draft
from orchestrator.approval_binding import fingerprint


def current(pending):
    if (pending or {}).get("purpose") != "route_design":
        return None
    return pending["request"]["draft"]


def proposal_question(draft):
    record = draft.get("inverse_design") or {}
    if not record.get("followup_question") or not record.get("program"):
        return None
    return {"parent_digest": draft["digest"], "requested_change": record["operator_request"],
            "question": record["followup_question"], "proposal_question": True}


def revision_reply(draft):
    record = draft.get("inverse_design") or {}
    edit = record.get("operator_edit") or {}
    if not edit or not record.get("program"):
        return draft["summary"]
    edges = []
    for action, change in zip(record["program"]["actions"], edit["action_changes"], strict=True):
        if action.get("op") == "connect" and change in ("added", "revised"):
            label = f"{action['source']} → {action['target']}"
            if action.get("when"):
                label += f" ({action['when']})"
            edges.append(label)
    removed = sum(edit.get("removed_by_source", {}).values())
    if not edges and not removed:
        return draft["summary"]
    ko = draft["language"] == "ko"
    revision = draft["revision"]
    lines = [f"{revision}차 초안에서 연결을 수정했습니다." if ko else f"Updated connections in draft {revision}."]
    lines.extend("• " + label for label in edges[:4])
    if len(edges) > 4:
        lines.append(f"외 {len(edges)-4}개 연결" if ko else f"{len(edges)-4} more connections")
    if removed:
        lines.append(f"이전 연결 {removed}개 제거" if ko else f"Removed {removed} previous connections.")
    if not draft.get("authored_graph"):
        lines.append("현재 초안은 아직 그래프 컴파일 검사를 통과하지 못했습니다." if ko else
                     "This draft still needs changes before the graph compiles.")
    return "\n".join(lines)


def compact_progress(payload):
    """Bounded topology identifiers only; no prompts, purposes, reasons or tool arguments."""
    if not isinstance(payload, dict):
        return {}
    event = {k: payload[k][:192] for k in ("session_id", "status") if isinstance(payload.get(k), str)}
    digest = payload.get("digest")
    if (event.get("status") == "finished" and isinstance(digest, str) and len(digest) == 64
            and all(c in "0123456789abcdef" for c in digest)):
        event["digest"] = digest
    actions = payload.get("build")
    if isinstance(actions, list) and 0 < len(actions) <= 96:
        event["build"] = [{key: item[key][:160] for key in ("op", "stage", "source", "target", "when")
                           if isinstance(item.get(key), str)} for item in actions if isinstance(item, dict)]
    return event


def projection(controller, state):
    activity = getattr(controller, "_route_design_activity", None)
    owner = (controller._state.run_id, controller._planning_session_id)
    if activity and activity[0] == owner:
        state["route_design_activity"] = activity[1]
        if len(activity) > 2 and activity[2]:
            state["route_design_build"] = activity[2]
    draft = current(state["pending_request"])
    if draft:
        try:
            verify_draft(draft)
            availability = environment_evidence(controller, draft["owner_names"])
            activation = draft.get("inverse_design", {}).get("activation_digest")
            state["route_design_stale"] = (not planning_recovery._idle_for_research(controller)
                                          or bool(activation and activation != inverse_route.activation_digest(
                                              controller, draft["owner_names"]))
                                          or draft["availability_digest"] != fingerprint(availability)
                                          or draft["setup_revision"] != state["setup"]["revision"])
        except (ValueError, KeyError, TypeError):
            state["route_design_stale"] = True


async def turn(controller, message, intent, scope, *, edit_contract=None, brief_fields=None):
    c = controller
    dialogue = dialogue_for(c)
    pending = dialogue.pending
    prior = current(pending)
    session = c._planning_session_id
    owner = (c._state.run_id, session)
    published_digest = None
    started = monotonic()
    handoff_question = None

    def unchanged():
        if scope != c._planning_intake_scope():
            raise ValueError("The conversation or pending review changed. Reopen the current plan.")

    def begin_recording():
        # Check the pinned model again after its last response, before invalidating
        # the previous recovery checkpoint. No destination is pinned outside Live.
        live_route()
        return planning_recovery.start_turn(dialogue, route_review=True)

    async def progress(phase, program=None):
        if owner != (c._state.run_id, c._planning_session_id):
            return
        actions = program if isinstance(program, list) else program.model_dump()["actions"] if program else None
        payload = compact_progress({"status": phase, "session_id": session, "build": actions})
        c._route_design_activity = (owner, phase, payload.get("build"))
        # Transient work must not append to the approval/restart journal before the turn commits.
        await c._broadcast_event({"type": "route_design_progress", "event_type": "route_design_progress",
                                  "run_id": owner[0], "payload": payload})

    try:
        unchanged()
        if (not planning_recovery._idle_for_research(c) or (scope["pending"] and scope["pending"]["kind"] != "conversation")
                or dialogue.test_policy or dialogue.test_bo_defaults):
            raise ValueError("Route design requires an idle research conversation.")
        if prior:
            verify_draft(prior)
            if (prior["run_id"], prior["session_id"]) != owner:
                raise ValueError("This experiment route belongs to another session.")
        if edit_contract is not None:
            from agents.core.orchestrator.decision import FEEDBACK_EDIT, feedback_review_codes
            if edit_contract != FEEDBACK_EDIT or intent != "revise_route_draft" or not feedback_review_codes(prior or {}):
                raise ValueError("This edit requires a current compiled adaptive review with an unresolved feedback or branch contract.")
        # Reopening an older receipt uses its original read contract. A new draft never inherits it.
        legacy_review = bool(prior and not inverse_route.independent_review(prior) and intent != "new_route_draft")
        configs, context, owners = inventory(c, include_studies=legacy_review)
        revision = c._setup_store().revision()
        prior_study = ((prior or {}).get("study_reference") or {}).get("study_id")
        stale = prior and (prior["environment"] != environment_digest(context, prior_study)
                           or prior["setup_revision"] != revision)
        if prior and intent != "new_route_draft" and prior.get("inverse_design") and not stale:
            try:
                inverse_route.verify_scope(c, prior, context, dialogue.values())
            except ValueError:
                stale = True
        if intent == "discard_route_draft" and prior:
            if not begin_recording():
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
        if intent == "confirm_pending" and stale:
            raise ValueError("This route is stale. Reopen it and request a new design before confirmation.")
        if intent == "confirm_pending" and (pending or {}).get("request", {}).get("edit_question"):
            raise ValueError("Resolve the pending edit clarification before confirming a route.")
        if intent == "revise_route_draft" and (stale or not (prior or {}).get("inverse_design", {}).get("program")):
            raise ValueError("The selected route or its scientific conditions changed. Request a fresh design.")
        if intent == "confirm_pending" and not stale:
            if not prior or prior["kind"] != "plan":
                raise ValueError("Clarify the requested experiment before confirming a route draft.")
            if prior.get("inverse_design"):
                inverse_route.verify_scope(c, prior, context, dialogue.values())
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
            if intent == "new_route_draft":
                trigger = "new_experiment"
            else:
                trigger = "environment_changed" if stale else "operator_revision" if prior else "initial_request"
            await progress("awaiting_model")
            try:
                edit_question = (pending or {}).get("request", {}).get("edit_question")
                if intent == "revise_route_draft" and edit_question and "question_evidence" in edit_question:
                    operator_question_evidence.verify_pending_question(c, edit_question, prior)
                if intent == "revise_route_draft" and edit_question and "canvas_receipt" in edit_question:
                    from app.operator_canvas import pending_handoff_question
                    if pending_handoff_question(prior) != edit_question:
                        raise ValueError("The handoff answer no longer matches the exact question and review.")
                if edit_question and edit_question.get("proposal_question") and proposal_question(prior) != edit_question:
                    raise ValueError("The reply belongs to a different proposal question.")
                reference = None
                author_message = message
                if edit_contract == "feedback_cycle.v1" and message.startswith("> "):
                    from app.feedback_resolution import quoted_answer
                    reference, author_message = quoted_answer(message)
                elif (intent == "revise_route_draft" and edit_question
                      and edit_question.get("requested_change","").startswith("> ")):
                    if edit_contract not in (None, "feedback_cycle.v1"):
                        raise ValueError("Select the current pending experiment review before answering.")
                    # The model classified a revision of this exact pending question; resume that contract.
                    edit_contract = "feedback_cycle.v1"
                    from app.feedback_resolution import quoted_answer
                    reference, _ = quoted_answer(edit_question["requested_change"])
                draft = await inverse_route.author(c, author_message, prior, configs, context, owners, dialogue.values(), trigger,
                                                   unchanged, operator_edit=intent == "revise_route_draft", progress=progress,
                                                   edit_question=edit_question,
                                                   **({"edit_contract": edit_contract} if edit_contract else {}),
                                                   **({"feedback_reference": reference} if reference else {}))
            except inverse_route.OperatorEditQuestion as question:
                unchanged()
                prior_answers = list(edit_question.get("prior_answers", ())) if edit_question else []
                requested_change = edit_question["requested_change"] if edit_question else message
                if edit_question:
                    prior_answers.append({"requested_change": requested_change, "question": edit_question["question"],
                                          "answer": message})
                question_context = {"parent_digest": prior["digest"], "requested_change": requested_change,
                                    "question": str(question), **({"prior_answers": prior_answers} if prior_answers else {})}
                if len(prior_answers) >= 8 or len(json.dumps(question_context, ensure_ascii=False).encode()) > 12000:
                    raise ValueError("Consolidate the experiment requirements into a new route review.")
                if question.resolution_receipt:
                    question_context["resolution_receipt"] = question.resolution_receipt
                if question.evidence is not None:
                    question_context["question_evidence"] = operator_question_evidence.save_receipt(c, question.evidence)
                if not begin_recording():
                    raise ValueError("A recoverable Live session is required for a route edit.")
                c._record_planning_message({"role": "operator", "content": message, "conversation_input": True})
                answer = str(question)
                await c._append_planning_message({"role": "orchestrator", "content": answer, "ok": True,
                                                  "route_edit_question_for": prior["digest"]})
                unchanged()
                # The draft survives; only an answer to this particular outstanding question can edit it.
                dialogue.pending = {**pending, "pending_id": str(uuid4()), "request": {"draft": prior,
                                    "edit_question": question_context}}
                try:
                    planning_recovery.finish_turn(dialogue, consumed=False)
                except Exception:
                    dialogue.pending = pending
                    raise
                return {"ok": True, "status": "route_edit_clarification", "message": answer,
                        "session": c.planning_snapshot()}
            draft["run_id"], draft["session_id"] = owner
            draft["setup_revision"] = revision
            draft["author_ms"] = round((monotonic() - started) * 1000)
            if destination := live_route():
                draft["live_route_revision"] = destination["route_revision"]
            if brief_fields is not None:
                draft["brief_fields"] = brief_fields
            elif intent != "new_route_draft" and prior and "brief_fields" in prior:
                draft["brief_fields"] = prior["brief_fields"]
            draft["digest"] = fingerprint(draft)
            from app.operator_canvas import pending_handoff_question
            handoff_question = pending_handoff_question(draft)
            answer, reviewed = handoff_question["question"] if handoff_question else revision_reply(draft), False
            if not handoff_question:
                handoff_question = proposal_question(draft)
                if handoff_question:
                    answer += "\n\n" + handoff_question["question"]
        unchanged()
        def verify_current():
            selected_study = (draft.get("study_reference") or {}).get("study_id")
            fresh_context = inventory(c, include_studies=not inverse_route.independent_review(draft))[1]
            if (c._setup_store().revision() != revision
                    or environment_digest(fresh_context, selected_study) != draft["environment"]):
                raise ValueError("The experiment conditions changed before the review was saved.")
            if draft.get("inverse_design"):
                inverse_route.verify_scope(c, draft, fresh_context, dialogue.values())

        verify_current()
        persist = begin_recording()
        if not persist:
            raise ValueError("A recoverable idle Live session is required for route review.")
        c._record_planning_message({"role": "operator", "content": message, "conversation_input": True})
        await c._append_planning_message({"role": "orchestrator", "content": answer, "ok": True,
                                          "route_design_digest": draft["digest"]})
        unchanged()
        verify_current()
        dialogue.language = draft["language"]
        dialogue.pending = {"kind": "conversation", "purpose": "route_design",
                            "pending_id": pending["pending_id"] if reviewed else str(uuid4()),
                            "description": answer, "request": {"draft": draft,
                            **({"reviewed_digest": draft["digest"]} if reviewed else {}),
                            **({"edit_question": handoff_question} if handoff_question else {})}}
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
        if handoff_question:
            status = "route_edit_clarification"
    except DecisionHold as held:
        c._route_design_activity = None
        return {"ok": False, "status": "route_review_held", "message": str(held), "hold": held.detail,
                "session": c.planning_snapshot()}
    except (OSError, RuntimeError, TypeError, ValueError, KeyError) as exc:
        c._route_design_activity = None
        return {"ok": False, "message": str(exc)[:400], "session": c.planning_snapshot()}
    finally:
        c._route_design_activity = None
        await c._broadcast_event({"type":"route_design_progress", "event_type":"route_design_progress",
                                  "run_id": owner[0], "payload": {"status": "finished", "session_id": session,
                                                                  "digest": published_digest}})
    return {"ok": True, "status": status, "message": answer, "session": c.planning_snapshot()}
