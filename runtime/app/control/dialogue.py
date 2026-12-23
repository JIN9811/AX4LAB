"""Route planning turns and serialize model responses."""

from __future__ import annotations

from experiments.disconnected_lab import campaign_chat_enabled
import json
import re
from datetime import datetime, timezone
from typing import Any
from copy import deepcopy
from contextlib import nullcontext
import httpx
from agents.base_agent import primary_planning_backend, live_route
from agents.core.orchestrator.decision import classify_chat_request
from agents.core.knowledge.context import (
    build_reference_context,
    mark_reference_delivered,
    record_reference_use,
)
from app.chat_attachment_routes import chat_options
from app import planning_schedule, session_context, session_context_window
from app.planning_evidence import EvidenceRecall, document_span, recent_origins
from fastapi import HTTPException
from app.planning_setup import propose_from_chat, planning_decision_settings
from orchestrator.experimental_setup import SetupConflict
from uuid import uuid4
from orchestrator.supervisor import normalize_operator_intent
from utils.test_mode_execution_profiles import TestModeExecutionProfileStore


# A standalone request to open the loaded plan is a UI action. Keep questions,
# changes and execution requests in normal intake.
_SAVED_REVIEW = re.compile(
    r"(?:(?:불러온|저장한|저장된)\s*(?:실험\s*)?(?:계획|조건|설정|셋업)(?:을|를)?\s*(?:그대로\s*)?"
    r"검토(?:만)?\s*(?:해(?:\s*(?:줘|주세요))?|하자|화면(?:을)?\s*열어(?:\s*(?:줘|주세요))?)|"
    r"(?:please\s+)?review\s+(?:the\s+)?(?:loaded|saved)\s+(?:experiment\s+)?(?:plan|setup))[.! ]*",
    re.I,
)


class PlanningDialogue:
    async def _record_campaign_turn(self, message, result):
        self._record_planning_message({"role":"operator","content":message,"conversation_input":True})
        await self._append_planning_message({"role":"orchestrator","content":result["message"],"ok":True})

    async def planning_message(
        self,
        *,
        message: str,
        goal: str | None = None,
        backend: str | None = None,
        constraints: dict[str, Any] | None = None,
        session_id: str | None = None,
        setup_context: dict | None = None,
        expected_pending_id: str | None = None,
        campaign_action=None,
    ) -> dict[str, Any]:
        """Run the top-level orchestrator model for live-planning discussion only."""
        if campaign_action is not None:
            if (not campaign_chat_enabled() or expected_pending_id is not None
                    or setup_context is not None or self._test_scenario.is_submitting()):
                raise ValueError("An explicit operator objective review is required")
            from app import campaign_chat
            async with self._planning_request_lock:
                result = campaign_chat.decide(self, session_id, campaign_action, message)
                if not result.get("replay"):
                    await self._record_campaign_turn(message, result)
                return {"ok":True, **result, "session":self.planning_snapshot(session_id=session_id)}
        automatic_input = self._test_scenario.is_submitting()
        if automatic_input and self._test_scenario._stopped():
            return {"ok": False, "message": "Automatic input stopped."}
        # Exact standalone safety controls bypass both model and planning lock.
        # Quotes, questions, negations and longer prose are not stop commands.
        safety_command = message.strip().casefold()
        if safety_command in {"stop", "정지"}:
            return await self.stop()
        if safety_command in {"emergency stop", "긴급정지", "긴급 정지"}:
            return await self.emergency_stop(source="planning_chat")
        current_request = self._planning_pending_request() or {}
        fields = constraints or {}
        running_chat = bool(fields.get("live_runtime_followup_queue_only") or fields.get("live_is_running")
                            or "live_pending_id" in fields)
        if running_chat and not automatic_input:
            from orchestrator.operator_followups import live_message_issue
            issue = live_message_issue(
                self._state, fields, pending=current_request, session_id=session_id,
                current_session=self._planning_session_id, expected_pending_id=expected_pending_id,
                running=bool(self._run_task and not self._run_task.done()) or self._planning_handoff_active(),
            )
            if issue:
                return {"ok": False, "message": issue, "session": self.planning_snapshot()}
        if self._test_scenario.active and not automatic_input:
            if message.strip() == self._test_scenario.trigger_message:
                return {"ok": True, "message": "Test scenario input already active.", "session": self.planning_snapshot()}
            # A running-session question or note does not replace the input producer.
            if not running_chat:
                self._test_scenario.cancel()
        if current_request.get("purpose") == "route_design" and session_id and session_id != self._planning_session_id:
            return {"ok": False, "message": "Use the session that owns this experiment review."}
        if current_request.get("purpose") == "route_design":
            # Classifying even a short answer includes the pending route. Never pass
            # a pinned brief to another endpoint (or to an unpinned legacy client).
            origin = current_request["request"]["draft"].get("live_route_revision")
            if origin and origin != (live_route() or {}).get("route_revision"):
                raise HTTPException(409, "Return to the original ORC endpoint or confirm a fresh brief.")
        try:
            self._apply_inference_backend(backend)
        except Exception as exc:
            return {"ok": False, "message": str(exc), "session": self.planning_snapshot(session_id=session_id)}
        self._cancel_pending_vllm_transition()
        self._bind_planning_session(session_id)
        with session_context_window.conversation(self):
            return await self._planning_message_in_session(message=message, goal=goal, backend=backend, constraints=constraints,
                session_id=session_id, setup_context=setup_context, expected_pending_id=expected_pending_id,
                automatic_input=automatic_input)

    async def _planning_message_in_session(self, *, message, goal, backend, constraints, session_id, setup_context,
                                           expected_pending_id, automatic_input):
        destination = live_route()
        planning_backend = (destination["provider"] if destination else backend or self._deps.agent_context.active_backend).strip().lower()
        self._ensure_planning_intro()
        constraints = deepcopy(constraints or {})
        self._planning_setup_projection()
        constraints.pop("orchestrator_action", None)
        clean_message = message.strip()
        if not clean_message:
            return {"ok": False, "message": "Planning message is empty.", "session": self.planning_snapshot(session_id=session_id)}
        from knowledge.credential_guard import admit_credential_free_text
        try:
            admit_credential_free_text(clean_message)
        except ValueError as exc:
            return {"ok": False, "message": str(exc), "session": self.planning_snapshot(session_id=session_id)}
        if setup_context is not None:
            self._validate_setup_context(setup_context, session_id)
        scope = self._planning_intake_scope()
        if expected_pending_id is not None and (not scope["pending"] or scope["pending"]["pending_id"] != expected_pending_id):
            return {"ok": False, "message": "Pending request changed. Review the current request before replying.",
                    "session": self.planning_snapshot()}
        pending = scope["pending"]
        if scope["running"] or (pending or {}).get("kind") in {"runtime_boundary","refresh_observation","planning_boundary"}:
            from orchestrator.operator_followups import changed
            if changed(self._state, constraints, "live_"):
                return {"ok": False, "message": "The run or specimen changed. Refresh Live before replying.",
                        "session": self.planning_snapshot()}
        from orchestrator.operator_followups import accepts_note, same_note_scope
        offer_note = accepts_note(scope) and not automatic_input and setup_context is None
        if (not pending and setup_context is None and not automatic_input and not constraints.get("design_workspace_selection")
                and re.fullmatch(r"(?:안녕(?:하세요)?|(?:ㅎㅇ){1,3}|hello|hi|hey)[!.?~ ]*", clean_message, re.I)):
            greeting = ("안녕하세요! 무엇을 도와드릴까요?" if not clean_message.isascii()
                        else "Hello! How can I help?")
            self._record_planning_message({"role": "operator", "content": clean_message})
            await self._append_planning_message({"role": "orchestrator", "content": greeting, "ok": True})
            return {"ok": True, "message": greeting, "session": self.planning_snapshot(session_id=session_id)}
        local_evidence = None
        campaign_enabled = False
        if (campaign_chat_enabled() and session_id == self._planning_session_id
                and session_id and not automatic_input and setup_context is None):
            from app import campaign_chat
            campaign_epoch = campaign_chat.authoring_epoch(self, session_id)
            campaign_enabled = campaign_epoch is not None
            if campaign_enabled and campaign_chat.is_review_phrase(clean_message):
                return {"ok":False, "status":"review_required", "message":"검토 창에서 현재 변경안을 확인해 주세요.",
                        "session":self.planning_snapshot(session_id=session_id)}
        selection = constraints.pop("design_workspace_selection", None)
        if selection is not None:
            from workspaces.design.agent_inputs import resolve_agent_inputs
            from workspaces.design.profile_reference import FIELDS, planning_draft, profile_reference
            if not isinstance(selection, dict) or set(selection) != set(FIELDS):
                raise ValueError("Invalid Design Workspace selection")
            selection = profile_reference(selection)
            if clean_message != planning_draft(selection):
                raise ValueError("The message does not match the selected Design Workspace revision")
            if (scope["running"] or any(scope["stop_flags"]) or (pending and pending["kind"] != "conversation")
                    or setup_context is not None or automatic_input or self._planning_request_lock.locked()):
                raise ValueError("Review the saved design in an idle planning conversation")
            resolve_agent_inputs(selection, memory_root=self._paths.memory_root, require_saved_final=True)
            intake = {"intent": "change_setup"}
        elif (not automatic_input and setup_context is None and not scope["running"]
              and session_id and session_id == self._planning_session_id and pending
              and pending.get("kind") == "conversation" and pending.get("purpose") in {"provide_inputs", "run_review"}
              and pending.get("request", {}).get("saved_setup_id") and _SAVED_REVIEW.fullmatch(clean_message)):
            intake = {"intent": "review_saved_setup"}
        else:
            from knowledge.chat_memory import manage_memory
            memory_result = manage_memory(self, clean_message, session_id)
            if memory_result is not None:
                # Memory management is display-only. Do not rebroadcast it on the
                # shared event stream or supply it as conversation to any model.
                self._record_planning_message({'role': 'operator', 'content': clean_message,
                    'knowledge_request': True, 'memory_management': True})
                self._record_planning_message({'role': 'orchestrator', 'content': memory_result['answer'],
                    'knowledge_request': True, 'memory_management': True, 'ok': memory_result['ok'],
                    'memory_receipt': memory_result.get('memory_receipt')})
                return {**memory_result, 'message': memory_result['answer'], 'session': self.planning_snapshot(session_id=session_id)}
            origins = recent_origins(self, session_id)
            if origins and chat_options(self).get("local_recall"):
                try:
                    local_evidence = EvidenceRecall.open(self, session_id)
                except HTTPException:
                    pass
            advice_enabled = bool(session_id and session_id == self._planning_session_id and not automatic_input
                                  and setup_context is None)
            catalog = self._planning_setup_catalog()
            with (primary_planning_backend(planning_backend) if planning_backend in {"vllm", "openai"} else nullcontext()):
                intake = await classify_chat_request(self._state, self._deps.agent_context, message=clean_message,
                    pending_id=pending["pending_id"] if pending else None,
                    context={"reference_check": local_evidence.check if local_evidence else None, "planning_questions": True, "runtime_note": offer_note, "route_design": not campaign_enabled and not automatic_input and setup_context is None and not scope["running"], "campaign_objective":campaign_enabled, "research_advice":advice_enabled, "request": {"pending_request": pending, "setup_context": setup_context,
                        "active_graph_id": catalog.graph_config.id,
                        **({"recent_attachment_answer": True} if local_evidence else {}),
                        **({"research_advice": "Use research_advice for a request to compare scientific explanations or rank evidence-backed next checks. Use revise_research_advice only for an explicit correction to the latest recommendation. Use measurement_preference for a read-only request to interpret a qualitative mechanical preference against measurements. Explicit campaign edits including ambiguous requests to change an objective still use research_objective. Ordinary questions and execution approvals retain their own intents."} if advice_enabled else {}),
                        **({"research_objective":"Use research_objective for questions, ambiguous follow-ups or requested changes to this campaign's scientific goal, criterion or loading protocol. Never use it for equipment approval."} if campaign_enabled else {}),
                        "conversation": self._planning_memory_context(limit=8, max_chars=700),
                        "instruction": "A setup context is editing/discussion only, never run approval. For observation refresh, confirm_pending requires an explicit request for a fresh observation, not yes or ordinary continue."},
                        "settings": planning_decision_settings(catalog, self._deps.orchestrator_agent_name)})
        current_scope = self._planning_intake_scope()
        is_note = intake["intent"] == "runtime_note"
        from app.planning_live_status import progress_question, status_message
        answer = None
        if (intake["intent"] in {"question", "planning_question"}
                and not automatic_input and setup_context is None and local_evidence is None
                and (scope == current_scope or same_note_scope(scope, current_scope))):
            if pending and pending["kind"] == "conversation":
                from app.planning_context import workcell_readback
                answer, status = workcell_readback(clean_message, pending)
            elif ((current_scope["running"] or current_scope["stage"] != "idle")
                  and (not pending or pending["kind"] in {"runtime_boundary", "refresh_observation",
                                                          "planning_boundary", "specimen"})
                  and progress_question(clean_message)):
                answer = status_message(self._state, current_scope, clean_message)
                status = "runtime_status"
        if answer:
            self._record_planning_message({"role": "operator", "content": clean_message})
            await self._append_planning_message({"role": "orchestrator", "content": answer,
                                                 "ok": True, "requires_response": False})
            return {"ok": True, "answer": answer, "message": answer, "status": status,
                    "session": self.planning_snapshot(session_id=session_id)}
        matches = (offer_note and same_note_scope(scope, current_scope)) if is_note else scope == current_scope
        if not matches:
            return {"ok": False, "message": "Request scope changed while classifying; review the current request.", "session": self.planning_snapshot()}
        allocation = None
        if "supplied_schedule" in constraints:
            from app import supplied_schedule
            from app.planning_dialogue import _existing_specimen, _same_supplied_request
            reference = constraints.pop("supplied_schedule")
            names_source = _existing_specimen(clean_message)
            if (session_id != self._planning_session_id or not session_id or automatic_input
                    or scope["mode"] != "live" or scope["running"] or setup_context or selection):
                raise ValueError("Use a new Live review for a single supplied specimen.")
            if pending or expected_pending_id:
                # A retried chat payload can echo the exact schedule. Keep the
                # server's copy, including its original route and ordinal.
                if (not pending or not expected_pending_id or not reference
                        or reference != pending.get("request", {}).get("supplied_schedule")
                        or intake["intent"] not in {"plan_active_workflow", "start_run", "confirm_pending"}
                        or not _same_supplied_request(pending, clean_message, expected_pending_id, names_source=names_source)):
                    raise ValueError("Use a new Live review for a different supplied specimen schedule.")
            elif names_source and intake["intent"] in {"plan_active_workflow", "start_run"}:
                allocation = await supplied_schedule.for_chat(self, reference)
            else:
                raise ValueError("Use a new Live review for a single supplied specimen.")
            if scope != self._planning_intake_scope():
                raise ValueError("The conversation changed. Refresh the schedule.")
        if local_evidence is not None:
            local_evidence.check()
            if intake["intent"] == "unclear":
                raise HTTPException(409, "Please clarify whether you are asking about earlier evidence or replying to the pending plan.")
        if intake["intent"] == "evidence_question":
            if setup_context is not None or self._planning_request_lock.locked():
                raise HTTPException(409, "Finish the active edit or turn before asking about earlier evidence.")
            async with self._planning_request_lock:
                if local_evidence is None:
                    raise HTTPException(409, "No recent evidence matches this session, run and authorized local model. Reattach the file.")
                with session_context.lease(self):
                    local_evidence.check()
                    return await self._planning_knowledge_question(message=clean_message, session_id=session_id,
                                                                   intake_scope=scope, recall=local_evidence)
        if intake["intent"] in {"research_advice", "revise_research_advice", "measurement_preference"}:
            from app import research_advice
            async with self._planning_request_lock:
                try:
                    if scope != self._planning_intake_scope():
                        raise research_advice.Hold("The campaign changed before review.")
                    if intake["intent"] == "measurement_preference":
                        from app.measurement_preference import review_preference
                        result = await review_preference(self._deps.agent_context, clean_message)
                    else:
                        result = await research_advice.deliberate(
                            self, clean_message, session_id, scope, revise=intake["intent"] == "revise_research_advice",
                        )
                except research_advice.Hold as exc:
                    result = {"status": "research_hold", "message": str(exc)}
                if scope != self._planning_intake_scope() or session_id != self._planning_session_id:
                    return {"ok": False, "status": "research_hold",
                            "message": "The research session changed. The advisory turn was not published."}
                self._record_planning_message({"role": "operator", "content": clean_message, "knowledge_request": True,
                                               "research_advice_only": True})
                ok = result["status"] in {"advisory_report", "preference_proposal", "preference_clarification"}
                entry = {"role": "orchestrator", "content": result["message"], "ok": ok,
                         "research_advice_only": True}
                if "band" in result:
                    entry["sources"] = [{"citation_id": result["band"]["citation_id"], "revision": result["band"]["source_sha256"]}]
                if "report" in result:
                    entry.update(research_advice=result["report"], sources=result["report"]["sources"],
                                 knowledge_delivery=result["knowledge_delivery"])
                try:
                    await self._append_planning_message(entry)
                except OSError:
                    return {"ok": False, "status": "publication_unconfirmed",
                            "message": "Report storage could not be confirmed. Check conversation history before retrying."}
                response = {"ok": ok, **result}
                if session_id == self._planning_session_id and scope["run_id"] == self._state.run_id:
                    response["session"] = self.planning_snapshot(session_id=session_id)
                return response
        if campaign_enabled and intake["intent"] == "research_objective":
            async with self._planning_request_lock:
                if campaign_chat.authoring_epoch(self, session_id) != campaign_epoch:
                    from objectives.store import ObjectiveConflict
                    raise ObjectiveConflict("The campaign changed while classifying this message")
                result = await campaign_chat.conversation(self, session_id, clean_message)
                await self._record_campaign_turn(clean_message, result)
                return {"ok":True, **result, "session":self.planning_snapshot(session_id=session_id)}
        if (campaign_enabled and not expected_pending_id and intake["intent"] in {"confirm_pending", "start_run", "unclear"}
                and campaign_chat.projection(self,session_id)):
            return {"ok":False, "status":"review_required", "message":"목표 변경과 실행 승인은 별도입니다. 현재 검토 내용을 확인해 주세요.",
                    "session":self.planning_snapshot(session_id=session_id)}
        if (intake["intent"] == "confirm_pending" and pending and pending.get("purpose") == "run_review"
                and pending["request"].get("agreed_inputs", {}).get("existing_specimen") is True
                and (automatic_input or scope["mode"] != "live" or expected_pending_id != pending["pending_id"]
                     or session_id != self._planning_session_id)):
            return {"ok": False, "message": "Confirm the current existing-specimen review in its Live session.",
                    "session": self.planning_snapshot()}
        if (intake["intent"] == "confirm_pending" and pending and pending.get("purpose") == "run_review"
                and pending.get("request", {}).get("review", {}).get("measurement_plan")
                and expected_pending_id != pending["pending_id"]):
            return {"ok": False, "message": "Confirm the exact measurement review shown in this session.",
                    "session": self.planning_snapshot()}
        if (intake["intent"] == "confirm_pending" and pending and pending.get("purpose") == "run_review"
                and getattr(self, "_restored_research_pending_id", None) == pending["pending_id"]
                and (expected_pending_id != pending["pending_id"] or session_id != self._planning_session_id)):
            raise SetupConflict("Submit the restored review from its current session and pending decision.")

        # The dialogue accepts a planning question under its existing read-only question contract.
        planning_question = intake["intent"] == "planning_question"
        if planning_question:
            intake = {**intake, "intent": "question"}
        if expected_pending_id is not None and intake["intent"] != "confirm_pending" and not (pending and pending["kind"] == "conversation"):
            return {"ok": False, "message": "Reply did not confirm the current request; no action taken."}
        if self._explicit_memory_text(clean_message) is not None:
            intake["intent"] = "question"
        has_route_draft = (pending or {}).get("purpose") == "route_design"
        concrete_route = has_route_draft and (pending["request"]["draft"].get("inverse_design") or {}).get("program")
        if concrete_route and intake["intent"] in {"unclear", "change_setup", "start_run"} and not setup_context:
            return {"ok": False, "message": "현재 경로의 어느 부분을 수정할지, 또는 별도의 새 실험을 설계할지 알려 주세요.",
                    "session": self.planning_snapshot()}
        if (intake["intent"] in {"infer_experiment_route", "design_experiment_route", "revise_route_draft", "new_route_draft"}
                or (has_route_draft and intake["intent"] in {"start_run", "change_setup", "confirm_pending", "discard_route_draft"})):
            if (automatic_input or setup_context is not None or selection or campaign_enabled
                    or self._planning_request_lock.locked() or scope["running"]):
                return {"ok": False, "message": "Finish the current operation before reviewing an experiment route."}
            if has_route_draft and (expected_pending_id != pending["pending_id"] or session_id != self._planning_session_id):
                return {"ok": False, "message": "Reopen the current route draft before editing or confirming it."}
            if (intake["intent"] in {"confirm_pending", "revise_route_draft", "new_route_draft"}
                    and (not has_route_draft or intake.get("pending_id") != pending["pending_id"])):
                return {"ok": False, "message": "The selected route review changed."}
            from app.route_conversation import turn as design_route
            async with self._planning_request_lock:
                with primary_planning_backend(planning_backend):
                    return await design_route(self, clean_message, intake["intent"], scope,
                                              **({"edit_contract": intake["edit_contract"]} if "edit_contract" in intake else {}))
        if intake["intent"] == "start_run":
            plc_rejection = await self._plc_service_start_rejection()
            if plc_rejection:
                return plc_rejection
            if rejection := self._new_series_rejection():
                return rejection
        # Idle research dialogue admits through the existing handoff only after
        # LLM-led collection/review. Runtime holds and owner setup stay unchanged.
        conversational = (not scope["running"] and (not pending or pending["kind"] == "conversation")
            and (intake["intent"] != "question" or planning_question)
            and (intake["intent"] != "change_setup" or selection or (pending and pending["kind"] == "conversation") or setup_context is not None)
            and self._explicit_memory_text(clean_message) is None)
        block = self._validate_setup_context(setup_context, session_id) if setup_context else None
        if conversational and (not block or block.get("conversation_input")):
            if self._planning_request_lock.locked():
                return {"ok": False, "message": "Live GUI orchestrator is still reasoning.", "session": self.planning_snapshot()}
            async with self._planning_request_lock:
                # Direct To ORC can precede the GUI greeting. Use the same mode
                # policy only for an idle Test controller, never replay or recovery.
                if (intake["intent"] == "plan_active_workflow" and scope["mode"] == "test"
                        and scope["stage"] == "idle" and not scope["specimen"] and not scope["loop"]
                        and not any(scope["stop_flags"]) and not self._state.is_paused
                        and not self._state.run_metadata.get("runtime_approvals")):
                    self.prepare_live_gui()
                    scope = self._planning_intake_scope()
                if intake["intent"] == "start_run" and not automatic_input and not block:
                    try:
                        schedule = planning_schedule.virtual_test_schedule(clean_message)
                    except ValueError as exc:
                        return {"ok": False, "message": str(exc), "session": self.planning_snapshot()}
                    if schedule or self._should_trigger_test_design(clean_message):
                        if not schedule:
                            self._record_planning_message({"role": "operator", "content": clean_message, "conversation_input": True})
                        return await self._run_test_mode_planning(goal=goal, constraints=constraints,
                            operator_message=clean_message, virtual_schedule=schedule)
                from app.planning_dialogue import dialogue_for
                dialogue = dialogue_for(self)
                if not automatic_input and (not pending or intake["intent"] in {"start_run", "plan_active_workflow"}):
                    dialogue.test_policy = {}
                    dialogue.test_bo_defaults = {}
                return await dialogue.turn(clean_message, intent=intake["intent"], goal=goal,
                    constraints=constraints, scope=scope, editing=block, profile_selection=selection,
                    reply_to=expected_pending_id if not automatic_input and session_id == self._planning_session_id else None,
                    **({"allocation": allocation} if allocation else {}))
        if intake["intent"] == "question":
            # Questions are a read-only ORC path.  They deliberately precede
            # every Setup/start/confirmation branch below.
            return await self._planning_knowledge_question(
                message=clean_message, session_id=session_id, intake_scope=scope,
            )
        if setup_context is not None:
            self._validate_setup_context(setup_context, session_id)
            if intake["intent"] in {"start_run", "confirm_pending"}:
                intake["intent"] = "unclear"
        if intake["intent"] == "confirm_pending" and pending and pending["kind"] == "refresh_observation":
            expected_refresh_scope = {"run_id": self._state.run_id, "loop": self._state.loop_count,
                "specimen_id": (self._state.current_experiment_spec or {}).get("specimen_id", "")}
            held = pending["request"]
            if (held.get("scope") != expected_refresh_scope or held.get("action") != "refresh_observation"
                    or held.get("held_checkpoint") != pending["pending_id"]):
                intake["intent"] = "unclear"
        if intake["intent"] == "change_setup":
            if session_id != self._planning_session_id:
                raise PermissionError("Use the canonical server planning session before changing setup")
            projection = self._planning_setup_projection()
            proposal_scope = self._planning_intake_scope()
            decision = await propose_from_chat(store=self._setup_store(), catalog=self._planning_setup_catalog(), projection=projection,
                state=self._state, ctx=self._deps.agent_context, message=clean_message,
                scope=proposal_scope, current_scope=self._planning_intake_scope,
                settings=planning_decision_settings(self._planning_setup_catalog(), self._deps.orchestrator_agent_name),
                block_id=setup_context["block_id"] if setup_context else None)
            self._record_planning_message({"role": "operator", "content": clean_message, "setup_context": setup_context})
            ok = decision["status"] in {"proposed", "unchanged"}
            answer = ("Draft proposed; review and confirm for the next new run."
                      if decision["status"] == "proposed" else decision["reason"])
            await self._append_planning_message({"role": "orchestrator", "content": answer, "ok": ok},
                                                message="Setup proposal reviewed.")
            if decision["status"] != "unchanged":
                await self.emit_runtime_event(event_type="planning_setup_changed", message="Setup proposal reviewed.", payload={"setup": self._planning_setup_projection()})
            return {"ok": ok, "decision": decision, "session": self.planning_snapshot()}
        if intake["intent"] in {"out_of_scope", "unclear"}:
            message = "This chat supports the current research workflow." if intake["intent"] == "out_of_scope" else "Please clarify the request and the pending action you intend to confirm."
            self._record_planning_message({"role": "operator", "content": clean_message, "setup_context": setup_context})
            await self._append_planning_message({"role": "orchestrator", "content": message, "ok": True})
            return {"ok": True, "message": message, "session": self.planning_snapshot()}
        if intake["intent"] == "confirm_pending" and pending and pending["kind"] == "setup_proposal":
            if session_id != self._planning_session_id:
                raise PermissionError("Use the canonical server planning session before confirming setup")
            block = pending["request"]
            result = await self.planning_setup_action({"action": "confirm", "proposal_id": pending["pending_id"],
                "expected_revision": block["revision"], "request_id": str(uuid4()),
                "session_id": self._planning_session_id, "target": "next_run"})
            return {**result, "session": self.planning_snapshot()}
        if is_note:
            return await self._queue_runtime_operator_followup_message(message=clean_message, goal=None,
                constraints=constraints, session_id=self._planning_session_id, intake_scope=scope, advisory=True)
        if intake["intent"] == "start_run" and scope["running"]:
            return {"ok": False, "message": "A run is already active; no new run was started.", "session": self.planning_snapshot()}
        if intake["intent"] == "confirm_pending" and pending and pending["kind"] == "refresh_observation":
            held = pending["request"]
            constraints["orchestrator_action"] = {"action": "refresh_observation", "held_checkpoint": held["held_checkpoint"], **held["scope"]}
            return await self._queue_runtime_operator_followup_message(message=clean_message, goal=goal,
                constraints=constraints, session_id=self._planning_session_id, intake_scope=scope)
        if self._planning_request_lock.locked():
            if intake["intent"] == "confirm_pending" and pending and pending["kind"] == "runtime_boundary":
                return await self._queue_runtime_operator_followup_message(
                    message=clean_message,
                    goal=goal,
                    constraints=constraints,
                    session_id=session_id,
                    intake_scope=scope,
                )
            return {
                "ok": False,
                "message": "Live GUI orchestrator is still reasoning.",
                "session": self.planning_snapshot(session_id=session_id),
            }

        async with self._planning_request_lock:
            return await self._planning_message_locked(
                message=clean_message,
                goal=goal,
                constraints=constraints,
                session_id=session_id,
                intake=intake,
                intake_scope=scope,
            )

    async def _planning_knowledge_question(self, *, message: str, session_id: str | None,
                                           intake_scope: dict[str, Any], attachment=None, recall: EvidenceRecall | None = None) -> dict[str, Any]:
        """Answer a grounded ORC question without invoking setup, runtime, or device reads."""
        if intake_scope != self._planning_intake_scope():
            return {"ok": False, "message": "Request scope changed; retry after refresh.", "session": self.planning_snapshot(session_id=session_id)}
        scoped = attachment is not None or recall is not None
        destination = live_route()
        reference = build_reference_context(self._deps.agent_context, consumer="orchestrator_agent", query=message,
            include_private=not scoped and (not destination or destination["local_recall"]),
            run_id=self._state.run_id, loop_id=str(self._state.loop_count))
        memory_receipt = None
        memory_pending_command = None
        memory_text = self._explicit_memory_text(message) if not scoped else None
        if memory_text:
            service = getattr(self._deps.agent_context, "knowledge_service", None)
            principal = getattr(self._deps.agent_context, "knowledge_principal", None)
            if service is None or principal is None:
                memory_receipt = {"status": "unavailable", "reason": "trusted_principal_required"}
            else:
                try:
                    from knowledge.chat_memory import proposal_scope
                    memory_scope = proposal_scope(memory_text, principal)
                except ValueError as exc:
                    answer = str(exc)
                    return {'ok': True, 'answer': answer, 'message': answer,
                            'memory_receipt': {'status': 'clarification_required'},
                            'session': self.planning_snapshot(session_id=session_id)}
                try:
                    memory_receipt = service.memory.command(principal, action="propose", payload={
                        "kind": "preference" if memory_scope['kind'] == 'user' else 'research_context', "content": memory_text, "source_refs": ["chat:explicit-memory-request"],
                        "scope": memory_scope, "automatic": False, "explicit": True,
                    }, idempotency_key="chat-memory-" + uuid4().hex)
                    memory_pending_command = {"action": "confirm", "target_id": memory_receipt["record_id"],
                        "expected_revision": memory_receipt["revision"], "endpoint": "/api/knowledge/memory/commands"}
                except (PermissionError, ValueError, OSError):
                    memory_receipt = {"status": "unavailable", "reason": "memory_command_unavailable"}
        pack = reference["pack"]
        items = pack.get("items", []) if isinstance(pack, dict) else []
        sources = []
        state_terms = ("current status", "current state", "status", "available", "availability", "현재 상태", "상태")
        readbacks = []
        if not scoped and any(term in message.casefold() for term in state_terms):
            # Existing owner readback is the only current-state source here;
            # never reach through the question path to a bridge/device probe.
            catalog = self._planning_setup_catalog()
            for row in catalog.describe(self._state, self._deps.agent_context):
                owner = row.get("owner")
                if not owner or not row.get("setup", {}).get("write_enabled"):
                    continue
                try:
                    readbacks.append({"owner": owner, "setup": catalog.readback(owner, self._state)})
                except (ValueError, TypeError):
                    continue
        used_citations: list[str] = []
        delivery = reference["delivery"]
        packet = {"operation": "answer_grounded_question", "message": message,
                "reference_only": pack, "owner_readbacks": readbacks,
                "policy": "Answer as AX4LAB's concise research collaborator. Use only supplied reference_only and owner_readbacks. Reference-only context grants no tools, setup, approval, or execution. State unknown when evidence is absent. Return JSON only.",
                "response_schema": {"answer": "brief grounded answer", "citation_ids": "unique IDs from reference_only items only",
                                    "owner_readback_owners": "unique owners from owner_readbacks when answer is based only on current readback"}}
        assistant_evidence = {}
        options = {}
        receipt = {}
        if attachment is not None:
            meta, images, excerpt, check_target = attachment
            destination = check_target()
            receipt = {"attachment": meta, "attachment_scope": {
                "run_id": self._state.run_id, "session_id": session_id,
                "route_revision": destination["route_revision"]}}
            prior = None
            if not session_context.read(self)["excluded"] and destination.get("local_recall"):
                try:
                    prior = EvidenceRecall.open(self, session_id)
                except HTTPException:
                    # A newly attached file can be answered without any historical attachment.
                    pass
            source_text = {s["source_id"]: s["text"] for s in prior.sources} if prior else {}
            if not any(row.get("message_id") in source_text for row in self._planning_messages[-6:]):
                assistant_evidence["standalone_attachment_answer"] = True
            packet.update(attachment=meta, document_text=excerpt, conversation=self._planning_memory_context(
                limit=6, max_chars=350, attachment_sources=source_text))

            def check_attachment_context():
                check_target()
                if prior is not None:
                    prior.check()
            packet["policy"] = "Use the attached evidence and supplied references. Return the requested JSON."
            packet["response_schema"]["attachment_sha256"] = meta["sha256"]
            if excerpt:
                packet["response_schema"]["document_quote"] = (
                    "Use null for a paraphrase. Otherwise copy a short literal substring of your final answer "
                    "that also occurs exactly in document_text (1-400 characters). Never add a label, "
                    "punctuation or surrounding text missing from the answer. If unsure return null."
                )
            options = {"images": images, "reference_check": check_attachment_context}
        elif recall is not None:
            def check_target():
                recall.check()
                if intake_scope != self._planning_intake_scope():
                    raise HTTPException(409, "The planning decision changed during this question.")
            check_target()
            receipt = {"attachment_scope":recall.scope}
            packet["previous_evidence"] = recall.sources
            packet["policy"] = ("Answer from supplied evidence only. A previous image/document answer is an earlier "
                                "interpretation, not the original file. If insufficient, return no evidence citations.")
            packet["response_schema"]["evidence_citations"] = [{"source_id":"delivered source_id", "quote":"exact supporting passage"}]
            options = {"reference_check":check_target}
        recall_delivered = False
        try:
            if not scoped:
                delivery = mark_reference_delivered(self._deps.agent_context, reference)
            response = await self._deps.agent_context.complete("orchestrator_plan", json.dumps(packet, ensure_ascii=False),
                timeout_s=45 if scoped else None, **options)
            if recall is not None:
                check_target()
                delivery = mark_reference_delivered(self._deps.agent_context, reference)
                recall_delivered = True
            response_value = json.loads(str(response.text))
            available = {str(item.get("citation_id") or item.get("record_id") or "") for item in items if isinstance(item, dict)}
            cited = response_value.get("citation_ids") if isinstance(response_value, dict) else None
            readback_owners = response_value.get("owner_readback_owners") if isinstance(response_value, dict) else None
            answer_value = response_value.get("answer") if isinstance(response_value, dict) else None
            known_readback_owners = {str(item.get("owner") or "") for item in readbacks if isinstance(item, dict)}
            if (not isinstance(answer_value, str) or not answer_value.strip() or len(answer_value) > 2_000 or
                    not isinstance(cited, list) or len(cited) != len(set(cited)) or
                    any(not isinstance(value, str) or value not in available for value in cited) or
                    not isinstance(readback_owners, list) or len(readback_owners) != len(set(readback_owners)) or
                    any(not isinstance(value, str) or value not in known_readback_owners for value in readback_owners) or
                    (not scoped and not cited and not readback_owners) or
                    (attachment is not None and response_value.get("attachment_sha256") != meta["sha256"])):
                raise ValueError("invalid grounded question response")
            answer, used_citations = answer_value.strip(), cited
            if attachment is not None and excerpt:
                span = document_span(answer, excerpt, response_value.get("document_quote"), meta["sha256"])
                if span:
                    assistant_evidence["document_span"] = span
            if recall is not None:
                trace = recall.receipt(response_value.get("evidence_citations"))
                assistant_evidence["evidence_recall"] = trace
                if trace["cited_ids"]:
                    answer += "\n\n" + recall.answer_note(trace)
                else:
                    answer = "The earlier answers do not establish that fact. Reattach the original file to inspect it."
                    used_citations = cited = []
            sources = [{
                "citation_id": item.get("citation_id") or item.get("record_id"),
                "record_id": item.get("record_id") or item.get("citation_id"),
                "title": item.get("title") or item.get("topic_id") or item.get("record_id") or item.get("citation_id"),
                "topic_id": item.get("topic_id", ""),
                "revision": str(item.get('revision') if isinstance(item.get('revision'), (str, int)) else pack.get('revision', ''))[:160],
                "source_revision": item.get("source_revision"),
                "freshness": item.get("freshness", ""),
            } for item in items if isinstance(item, dict) and (item.get("citation_id") or item.get("record_id")) in set(cited)]
        except (ValueError, TypeError, RuntimeError, OSError, httpx.HTTPError):
            if recall_delivered:
                check_target()
                public_use = record_reference_use(self._deps.agent_context, reference, "", citation_ids=[])
                raise HTTPException(502, {"message": "The local model returned an invalid evidence citation.",
                    "evidence_recall": recall.receipt([]), "knowledge_delivery": public_use}) from None
            if recall is not None:
                check_target()
                raise HTTPException(502, {"message": "Delivery to the local model could not be confirmed.",
                    "evidence_recall": {"retrieved_ids": [s["source_id"] for s in recall.sources],
                                        "delivery_status": "unconfirmed", "cited_ids": []}}) from None
            if scoped:
                raise HTTPException(502, "The selected endpoint did not return a valid attachment answer.") from None
            answer = ("I can’t provide a grounded answer right now; the available context is unknown rather than "
                      "authorization to infer a capability or current state.")
        if memory_receipt and memory_receipt.get("status") == "candidate":
            answer += " Memory confirmation is needed before that candidate becomes active; it does not approve setup or execution."
        if scoped:
            check_target()
            if not recall_delivered:
                delivery = mark_reference_delivered(self._deps.agent_context, reference)
            if intake_scope != self._planning_intake_scope():
                raise HTTPException(409, "Live context changed while waiting for the attachment answer.")
        delivery = record_reference_use(self._deps.agent_context, reference, answer, citation_ids=used_citations)
        if intake_scope != self._planning_intake_scope():
            return {"ok": False, "message": "Request scope changed; retry after refresh.", "session": self.planning_snapshot(session_id=session_id)}
        self._record_planning_message({"role": "operator", "content": message, "knowledge_request": True, **receipt})
        assistant_entry = {"role": "orchestrator", "content": answer, "ok": True, "sources": sources,
                           "citation_metadata": {"authority": "reference_only", "revision": pack.get("revision", ""),
                                                 "scope_ref": pack.get("scope_ref", "public")},
                           "knowledge_delivery": delivery, "memory_receipt": memory_receipt,
                           "memory_pending_command": memory_pending_command}
        if intake_scope != self._planning_intake_scope():
            return {"ok": False, "message": "Request scope changed; retry after refresh.", "session": self.planning_snapshot(session_id=session_id)}
        if not scoped:
            await self._append_planning_message(assistant_entry)
        else:
            # The general SSE stream is shared across sessions.
            self._record_planning_message({**assistant_entry, **receipt, **assistant_evidence})
        if intake_scope != self._planning_intake_scope():
            return {"ok": False, "message": "Request scope changed; retry after refresh.", "session": self.planning_snapshot(session_id=session_id)}
        return {"ok": True, **receipt, **assistant_evidence, "message": answer, "answer": answer, "sources": sources,
                "citation_metadata": assistant_entry["citation_metadata"], "knowledge_delivery": delivery,
                "memory_receipt": memory_receipt, "memory_pending_command": memory_pending_command,
                "session": self.planning_snapshot(session_id=session_id)}

    @staticmethod
    def _explicit_memory_text(message: str) -> str | None:
        """Bounded imperative parser; semantic chat classification remains the default."""
        value = message.strip()
        lowered = value.casefold()
        for prefix in ("remember ", "remember:", "기억해 ", "기억해줘 ", "기억해:", "기억해줘:"):
            if lowered.startswith(prefix):
                content = value[len(prefix):].strip()
                return content or None
        return None

    async def _planning_message_locked(
        self,
        *,
        message: str,
        goal: str | None,
        constraints: dict[str, Any],
        session_id: str | None,
        intake: dict | None = None,
        intake_scope: dict | None = None,
        research_identity: dict | None = None,
        workcell_inputs: dict | None = None,
        recorded_entry: dict | None = None,
    ) -> dict[str, Any]:
        """Handle one operator message while the Live GUI planning lock is held."""
        if intake is None:
            # Internal callers use the same semantic boundary, not a private bypass.
            return await self.planning_message(message=message, goal=goal, constraints=constraints, session_id=session_id)
        if intake_scope != self._planning_intake_scope():
            return {"ok": False, "message": "Request scope changed; retry after refresh.", "session": self.planning_snapshot()}
        can_start = intake["intent"] == "start_run"
        can_confirm = intake["intent"] == "confirm_pending"
        now = datetime.now(timezone.utc).isoformat()
        operator_intent = normalize_operator_intent(message)
        user_entry = {
            "role": "operator",
            "content": message,
            "timestamp": now,
            "goal": goal or self._state.active_goal,
            "constraints": constraints,
            "operator_intent": operator_intent,
        }
        user_entry = recorded_entry if recorded_entry is not None else self._record_planning_message(user_entry)
        boundary = self._state.run_metadata.get("orchestrator_planning_boundary", {})
        if can_confirm and boundary.get("status") == "deferred":
            # No RunLoop exists yet: this explicit reply resumes only admission.
            metadata = self._state.run_metadata
            metadata.setdefault("operator_followup_context", []).append({"message": message, "source": "planning_reply"})
            metadata["orchestrator_review_revision"] = int(metadata.get("orchestrator_review_revision", 0)) + 1
            handoff = self._start_planning_handoff_background if self._test_scenario.is_submitting() else self._handoff_planning_to_design
            return await handoff(goal=boundary["goal"],
                constraints=deepcopy(boundary["constraints"]), new_series=False)
        target_agent = str(
            constraints.get("live_chat_target_resolved")
            or constraints.get("live_chat_target")
            or constraints.get("live_selected_agent")
            or "operator"
        )
        selected_agent = str(constraints.get("live_selected_agent") or "")
        selected_node = str(
            constraints.get("live_selected_node_id")
            or constraints.get("live_selected_graph_node_id")
            or selected_agent
            or target_agent
            or self._state.stage.value
        )
        selected_trace_id = str(constraints.get("live_selected_trace_id") or "")
        selected_event_key = str(constraints.get("live_selected_event_key") or "")
        selected_report_section_text = str(constraints.get("live_selected_report_section_text") or "")
        chat_mode = str(constraints.get("live_chat_mode") or "ask")
        run_context = {
            "run_id": constraints.get("live_run_id") or self._state.run_id,
            "mode": constraints.get("live_mode") or self._state.mode.value,
            "stage": constraints.get("live_stage") or self._state.stage.value,
            "is_running": bool(constraints.get("live_is_running", bool(self._run_task and not self._run_task.done()))),
            "active_goal": constraints.get("live_active_goal") or self._state.active_goal,
        }
        await self.emit_runtime_event(
            event_type="user_reply",
            message="Operator reply submitted from Live GUI.",
            payload={
                "latest": user_entry,
                "session_id": session_id or self._planning_session_id or "",
                "agent_id": target_agent,
                "target_agent_id": target_agent,
                "selected_agent_id": selected_agent,
                "stage": selected_node,
                "node_id": selected_node,
                "selected_node_id": selected_node,
                "selected_graph_node_id": constraints.get("live_selected_graph_node_id") or "",
                "trace_id": selected_trace_id,
                "selected_trace_id": selected_trace_id,
                "event_key": selected_event_key,
                "selected_event_key": selected_event_key,
                "selected_event_id": constraints.get("live_selected_event_id") or "",
                "selected_event_type": constraints.get("live_selected_event_type") or "",
                "selected_report_section": constraints.get("live_selected_report_section") or "",
                "selected_report_section_text": selected_report_section_text,
                "selected_report_section_text_excerpt": selected_report_section_text[:600],
                "run_context": run_context,
                "live_run_id": run_context["run_id"],
                "live_mode": run_context["mode"],
                "live_stage": run_context["stage"],
                "live_is_running": run_context["is_running"],
                "live_active_goal": run_context["active_goal"],
                "chat_mode": chat_mode,
                "chat_target_mode": constraints.get("live_chat_target_mode") or "",
                "operator_intent": operator_intent,
                "source": "live_gui",
            },
            level="INFO",
        )

        # Display constraints never grant queue or execution authority.
        if intake_scope != self._planning_intake_scope():
            return {"ok": False, "message": "Request scope changed; retry after refresh.", "session": self.planning_snapshot()}
        runtime_followup_active = can_confirm and bool(intake_scope["pending"] and intake_scope["pending"]["kind"] == "runtime_boundary")
        if runtime_followup_active:
            from orchestrator.operator_followups import submission_issue
            issue = submission_issue(self._state, constraints)
            if issue:
                return {"ok": False, "message": issue, "session": self.planning_snapshot()}
            await self._queue_runtime_operator_followup(
                message=message,
                goal=goal,
                constraints=constraints,
                session_id=session_id,
                user_entry=user_entry,
                append_ack=bool(constraints.get("live_runtime_followup_queue_only")),
            )
            if bool(constraints.get("live_runtime_followup_queue_only")):
                return {"ok": True, "message": "Runtime follow-up queued.", "session": self.planning_snapshot(session_id=session_id)}

        if can_confirm and not runtime_followup_active and self._state.run_metadata.get("pending_specimen_input"):
            if self._should_route_specimen_printer_choice(message):
                self._ensure_pending_specimen_printer_choice()
            return await self._handle_pending_specimen_operator_input(message=message, session_id=session_id)

        if (can_start and not runtime_followup_active and research_identity is None
                and self._should_trigger_test_design(message) and not self._test_scenario.is_submitting()):
            return await self._run_test_mode_planning(goal=goal, constraints=constraints, operator_message=message)

        if can_confirm and not runtime_followup_active and self._should_route_specimen_printer_choice(message):
            self._ensure_pending_specimen_printer_choice()
            return await self._handle_pending_specimen_operator_input(message=message, session_id=session_id)

        if can_start and not runtime_followup_active:
            readiness = self._planning_start_readiness(goal=goal, constraints=constraints,
                                                       include_history=research_identity is None)
            if readiness["missing"]:
                return await self._request_missing_design_values(readiness, session_id=session_id)
            admitted = readiness["constraints"]
            if research_identity is not None:
                from app.planning_research_review import review_identity
                if research_identity.get("measurement_plan_sha256"):
                    return {"ok": False, "message": "Measurement review does not authorize a Design or device run.",
                            "session": self.planning_snapshot()}
                if review_identity(self, admitted) != research_identity:
                    return {"ok": False, "message": "Setup or route changed. Request a new review before execution.",
                            "session": self.planning_snapshot()}
            handoff = self._start_planning_handoff_background if self._test_scenario.is_submitting() else self._handoff_planning_to_design
            return await handoff(
                goal=str(readiness.get("goal") or goal or self._state.active_goal),
                constraints=admitted,
                **({"workcell_inputs": workcell_inputs} if workcell_inputs and research_identity else {}),
            )

        prompt = await self._build_live_orchestrator_prompt(
            operator_message=message,
            goal=goal or self._state.active_goal,
            constraints=constraints,
        )

        try:
            response, response_message = await self._complete_live_planning_prompt(
                prompt=prompt
            )
            assistant_entry = {
                "role": "orchestrator",
                "content": response.text,
                "reasoning": self._extract_reasoning(response.raw),
                "token_usage": self._extract_token_usage(response.raw),
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "model": response.model,
                "ok": True,
            }
            ok = True
        except Exception as exc:
            assistant_entry = {
                "role": "orchestrator",
                "content": (
                    "Live GUI 오케스트레이터 호출에 실패했습니다. "
                    "NemoClaw/Ollama 연결과 모델 상태를 확인하세요.\n"
                    f"error={exc.__class__.__name__}: {exc}"
                ),
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "model": None,
                "ok": False,
            }
            ok = False
            response_message = "Live GUI orchestrator_plan call failed."

        await self._append_planning_message(
            assistant_entry,
            level="INFO" if ok else "ERROR",
            message=response_message,
        )
        return {"ok": ok, "message": response_message, "session": self.planning_snapshot(session_id=session_id)}

    async def bootstrap_live_orchestrator(
        self,
        *,
        goal: str | None = None,
        backend: str | None = None,
        constraints: dict[str, Any] | None = None,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        """Warm up and start the Live GUI orchestrator before the operator sends text."""
        try:
            self._apply_inference_backend(backend)
        except Exception as exc:
            return {"ok": False, "message": str(exc), "session": self.planning_snapshot(session_id=session_id)}
        self._cancel_pending_vllm_transition()
        self._bind_planning_session(session_id)
        self.prepare_live_gui(goal=goal, backend=backend, reset=False)
        if self._planning_bootstrapped:
            return {
                "ok": True,
                "message": "Live GUI orchestrator bootstrap already completed.",
                "session": self.planning_snapshot(session_id=session_id),
            }
        if self._planning_request_lock.locked():
            return {
                "ok": False,
                "message": "Live GUI orchestrator is already starting.",
                "session": self.planning_snapshot(session_id=session_id),
            }

        async with self._planning_request_lock:
            if self._planning_bootstrapped:
                return {
                    "ok": True,
                    "message": "Live GUI orchestrator bootstrap already completed.",
                    "session": self.planning_snapshot(session_id=session_id),
                }

            prompt = json.dumps({"operation": "research_greeting", "instruction":
                "Return only a warm, concise greeting in English first, then Korean below, one short paragraph each separated by a blank line. "
                "Introduce yourself as AX4LAB's orchestrator and ask what the user would like to work on. "
                "Do not assume the user's role, domain or task. Do not suggest examples, equipment or workflows. "
                "No JSON, headings, bullets, status tags or emoji. This is only a greeting, not planning or execution."}, ensure_ascii=False)

            try:
                response, response_message = await self._complete_live_planning_prompt(prompt=prompt)
                from app.planning_dialogue import plain_message
                assistant_entry = {
                    "role": "orchestrator",
                    "content": plain_message(response.text),
                    "reasoning": self._extract_reasoning(response.raw),
                    "token_usage": self._extract_token_usage(response.raw),
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "model": response.model,
                    "ok": True,
                    "bootstrap": True,
                }
                self._planning_bootstrapped = True
                ok = True
            except Exception as exc:
                assistant_entry = {
                    "role": "orchestrator",
                    "content": (
                        "Live GUI 오케스트레이터 초기 호출에 실패했습니다. "
                        "send를 누르면 동일한 orchestrator_plan 경로로 다시 호출할 수 있습니다.\n"
                        f"error={exc.__class__.__name__}: {exc}"
                    ),
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "model": None,
                    "ok": False,
                    "bootstrap": True,
                }
                ok = False
                response_message = "Live GUI orchestrator bootstrap failed."

            await self._append_planning_message(
                assistant_entry,
                event_type="planning_bootstrap",
                level="INFO" if ok else "ERROR",
                message=response_message,
            )
            return {"ok": ok, "message": response_message, "session": self.planning_snapshot(session_id=session_id)}

    async def _run_test_mode_planning(
        self,
        *,
        goal: str | None,
        constraints: dict[str, Any],
        operator_message: str,
        virtual_schedule: dict[str, int] | None = None,
    ) -> dict[str, Any]:
        """Keep test facts private; an LLM operator reveals them through chat."""
        if rejection := self._new_series_rejection():
            return rejection
        if self._test_scenario.active:
            return {"ok": False, "message": "Test scenario input already active.", "session": self.planning_snapshot()}
        from app.test_bo_settings import load_test_bo_defaults, with_initial_design
        inline_printer_choice = "virtual_bridge" if virtual_schedule else self._parse_inline_test_mode_printer_choice(operator_message)
        try:
            # Read the selected devices and their shared count from the same revision.
            store = TestModeExecutionProfileStore(self._test_mode_execution_profiles_path)
            settings = store.resolve(inline_printer_choice) if inline_printer_choice else store.snapshot()
            if rejection := self._test_profile_rejection(settings):
                return rejection
            bo_defaults = load_test_bo_defaults(paths=self._paths)
            # Explicit request values precede workspace defaults, including the
            # existing nested contract representation of the LHS count.
            geometry_options = planning_schedule.virtual_test_options(operator_message, constraints)
            requested = {**deepcopy(constraints), **geometry_options}
            initial = (requested.get("design_optimization") or {}).get("initial_design") or {}
            if "size" in initial and "initial_design_size" not in requested:
                requested["initial_design_size"] = initial["size"]
            inputs = with_initial_design({**bo_defaults, **requested, **(virtual_schedule or {})})
            # This is a new planning request. Never inherit the previous run's
            # cap here; _reviewed_run_inputs binds it after fresh admission.
            inputs["test_total_cycles"] = settings["total_cycles"]
            if inline_printer_choice:
                inputs["test_mode_profile"] = settings
            if virtual_schedule:
                inputs["test_total_cycles"] = virtual_schedule[planning_schedule.TOTAL]
            from utils.gyroid_contract import parameter_space, validate_candidate
            parameter_space(inputs, required=True)
            validate_candidate(inputs)
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            return {"ok": False, "message": f"Invalid test BO settings: {exc}", "session": self.planning_snapshot()}
        defaults = self._default_test_constraints(inputs)
        # LHS selects these coordinates. Do not turn an old fixed test point
        # into a conflicting condition when a narrower workspace range is saved.
        for key in ("cell_size_mm", "wall_thickness_mm"):
            if key not in constraints:
                defaults.pop(key, None)
        # A test preset's scientific objective is not the UI's previous planning
        # goal. Keep its objective consistent with the private scenario inputs.
        from utils.research_objective import uses_sea
        base_goal = ("Maximize specific energy absorption (SEA, J/g) of the compression specimen."
                     if uses_sea(defaults) else goal or str(defaults.get("objective_type") or "Compare compression specimens"))
        if inline_printer_choice:
            defaults = self._apply_specimen_printer_choice_to_spec(defaults, inline_printer_choice)
        if virtual_schedule or planning_schedule.cleanup_shortcut(operator_message):
            from utils.test_mode_execution_profiles import AGENT_POLICY_KEYS, is_resolved_all_virtual_bridge
            if (not is_resolved_all_virtual_bridge(defaults, mode=self._state.mode)
                    or any(defaults["execution_policy"].get(key) != "preflight_only" for key in AGENT_POLICY_KEYS.values())):
                return {"ok": False, "message": "Review Test Mode. All devices must be virtual for this request.",
                        "session": self.planning_snapshot()}
        from app.planning_dialogue import dialogue_for
        dialogue = dialogue_for(self)
        dialogue.test_bo_defaults = deepcopy({key: inputs[key] for key in bo_defaults})
        # Execution transport policy is selected by the user's test command;
        # test BO defaults are separate, lower-priority research inputs. They
        # are snapshotted here, shown at review, and never reread during a run.
        policy_keys = {"test_mode_autofill", "printer_test_path", "test_mode_profile", "execution_policy", "print", "ejection", "test_mode", "mode",
                       "test_total_cycles",
                       "test_printer_transport", "allow_test_printer_live", "allow_test_equipment_live",
                       "equipment_agentic_confirm_execute", "prefer_http_artifact"}
        dialogue.test_policy = {k: deepcopy(v) for k, v in defaults.items() if k in policy_keys}
        operator_inputs = {}
        if virtual_schedule:
            # Interpret the operator's unmodified words before generating any answers.
            turn = await dialogue.turn(operator_message, intent="start_run", constraints=geometry_options,
                                       virtual_trigger=True)
            if not turn["ok"]:
                return turn
            operator_inputs = turn["operator_inputs"]
            base_goal = operator_inputs.get("goal", base_goal)
        started = self._test_scenario.start(goal=base_goal, constraints=defaults, trigger_message=operator_message.strip(),
            **({"operator_inputs": operator_inputs} if operator_inputs else {}), **geometry_options)
        return {"ok": started, "message": "Automatic test scenario input scheduled." if started else "Test scenario input already active.",
                "session": self.planning_snapshot()}

    def _planning_handoff_active(self) -> bool:
        task = self._planning_handoff_task
        return bool(task and not task.done())
