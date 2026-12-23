"""Planning snapshot, greetings and operator follow-ups."""

from __future__ import annotations

from experiments.disconnected_lab import campaign_chat_enabled
import asyncio
from datetime import datetime, timezone
from typing import Any
from copy import deepcopy
from app.chat_attachment_routes import chat_options
from orchestrator.state import Stage
from orchestrator import operator_followups
from orchestrator.supervisor import (
    build_decision_record,
    build_mission_contract,
    build_orchestrator_followup,
    build_orchestrator_handoff_packet,
    normalize_operator_intent,
)
from utils.research_objective import has_research_goal
from utils.ids import make_event_id
from app.planning_display import PLANNING_TRANSCRIPT_MEMORY_LIMIT
from app.control.contracts import PLANNING_TRANSCRIPT_PAGE_LIMIT


class PlanningTranscript:
    def planning_snapshot(self, *, session_id: str | None = None) -> dict[str, Any]:
        """Return current live-planning context with only the latest transcript page."""
        page = self.planning_messages_page(session_id=session_id, limit=PLANNING_TRANSCRIPT_PAGE_LIMIT)
        state = self._planning_state_payload()
        if session_id and campaign_chat_enabled():
            from app.campaign_chat import projection
            edit = projection(self, session_id)
            if edit:
                state["campaign_objective_review"] = edit
        destination = chat_options(self)
        return {
            "attachment_options": destination,
            "chat_options": destination,
            "messages": page["messages"],
            "message_total": page["message_total"],
            "messages_loaded": page["messages_loaded"],
            "message_limit": page["message_limit"],
            "has_more_messages": page["has_more_messages"],
            "next_before": page["next_before"],
            "transcript_path": page["transcript_path"],
            "state": state,
            "runtime": self._runtime_profile(),
            "is_running": bool(self._run_task and not self._run_task.done()) or self._planning_handoff_active(),
            "is_planning_busy": self._planning_request_lock.locked() or self._planning_handoff_active(),
            "planning_session_id": self._planning_session_id,
        }

    def prepare_live_gui(
        self,
        *,
        goal: str | None = None,
        backend: str | None = None,
        reset: bool = False,
    ) -> dict[str, Any]:
        """Prepare the shared controller state for the live GUI without starting hardware."""
        if self._admitting_execution or (self._run_task and not self._run_task.done()) or self._planning_handoff_active():
            return self.planning_snapshot()
        self._apply_inference_backend(backend)
        from app.planning_recovery import planning_mode
        self._state.mode = planning_mode()
        if has_research_goal(goal):
            self._state.active_goal = goal
        if reset:
            self._reset_planning_transcript()
            self._planning_bootstrapped = False
        self._ensure_planning_intro()
        return self.planning_snapshot()

    def _bind_planning_session(self, session_id: str | None) -> None:
        """Bind Live GUI to a shared server-side conversation for all open windows."""
        if session_id:
            self.restore_live_research(session_id)
        if self._planning_session_id is None:
            self._planning_session_id = self._state.active_session_id
        # A newly opened browser window may have a different local id. Do not clear
        # the server-side Live GUI transcript; only an explicit controller reset rotates the transcript.
        return

    def restore_live_research(self, session_id: str | None) -> None:
        from app.planning_recovery import restore_review
        restore_review(self, session_id, limit=PLANNING_TRANSCRIPT_MEMORY_LIMIT)

    def _ensure_planning_intro(self) -> None:
        """Keep the Live GUI session initialized without injecting static chat copy."""
        return

    async def _append_planning_message(
        self,
        entry: dict[str, Any],
        *,
        event_type: str = "planning_message",
        level: str = "INFO",
        message: str = "Live GUI planning message updated.",
    ) -> None:
        """Append one Live GUI message and broadcast a compact event for incremental display."""
        stored_entry = self._record_planning_message(entry)
        await self._broadcast_event(
            {
                "event_id": f"evt-planning-{stored_entry.get('transcript_index', 0)}",
                "run_id": self._state.run_id,
                "experiment_id": self._state.experiment_id,
                "event_type": event_type,
                "level": level,
                "message": message,
                "payload": {"latest": self._compact_planning_message_for_event(stored_entry)},
                "state": self._planning_state_context(),
            }
        )

    def _append_orchestrator_metadata(self, key: str, record: dict[str, Any], *, limit: int = 200) -> None:
        records = self._state.run_metadata.setdefault(key, [])
        if not isinstance(records, list):
            records = []
            self._state.run_metadata[key] = records
        records.append(record)
        del records[:-limit]

    @staticmethod
    def _format_orchestrator_followup_message(followup: dict[str, Any]) -> str:
        concerns = followup.get("concerns") if isinstance(followup.get("concerns"), list) else []
        concerns_text = ", ".join(str(item) for item in concerns[:4]) if concerns else "none"
        options = followup.get("options") if isinstance(followup.get("options"), list) else []
        options_text = ""
        if options:
            options_text = "\n- options: " + "; ".join(
                str(item.get("label") or item.get("id") or item) for item in options[:3] if isinstance(item, dict)
            )
        return (
            "Orchestrator supervisor follow-up\n"
            f"- stage: {followup.get('stage', '-')} / trigger: {followup.get('trigger', '-')}\n"
            f"- 판단: {followup.get('opinion', '-')}\n"
            f"- 우려: {concerns_text}\n"
            f"- 추천: {followup.get('recommendation', '-')}"
            f"{options_text}"
        )

    async def _record_planning_orchestrator_followup(
        self,
        *,
        stage: Stage,
        trigger: str,
        payload: dict[str, Any] | None = None,
        next_stage: Stage | None = None,
        guardian_context: dict[str, Any] | None = None,
        level: str = "INFO",
    ) -> dict[str, Any]:
        followup = build_orchestrator_followup(
            state=self._state,
            stage=stage,
            trigger=trigger,
            payload=payload or {},
            next_stage=next_stage,
            guardian_context=guardian_context,
        )
        self._append_orchestrator_metadata("orchestrator_followups", followup)
        self._state.run_metadata["latest_orchestrator_followup"] = followup
        await self._append_planning_message(
            {
                "schema": "live_chat_message.v1",
                "role": "orchestrator",
                "message_type": "warning" if followup.get("concerns") else "decision",
                "content": self._format_orchestrator_followup_message(followup),
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "model": "orchestrator_supervisor",
                "ok": followup.get("status") != "error",
                "orchestrator_followup": followup,
                "requires_response": bool(followup.get("requires_response")),
                "evidence_refs": followup.get("evidence_refs", []),
            },
            event_type="planning_orchestrator_followup",
            level=level,
            message=f"Orchestrator supervisor follow-up recorded for {stage.value}.",
        )
        return followup

    def _runtime_followup_is_active(self, constraints: dict[str, Any]) -> bool:
        """Return True when a Live GUI chat message should be routed into the active runtime loop."""
        if bool(constraints.get("live_runtime_followup_queue_only")):
            return True
        if bool(constraints.get("live_is_running")):
            return True
        if self._run_task and not self._run_task.done():
            return True
        return self._planning_handoff_active()

    def _operator_followup_record(
        self,
        *,
        message: str,
        goal: str | None,
        constraints: dict[str, Any],
        session_id: str | None,
        user_entry: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        now = datetime.now(timezone.utc).isoformat()
        target_agent = str(
            constraints.get("live_chat_target_resolved")
            or constraints.get("live_chat_target")
            or constraints.get("live_selected_agent")
            or "orchestrator"
        )
        selected_agent = str(constraints.get("live_selected_agent") or "")
        selected_node = str(
            constraints.get("live_selected_node_id")
            or constraints.get("live_selected_graph_node_id")
            or selected_agent
            or target_agent
            or self._state.stage.value
        )
        issue = operator_followups.submission_issue(self._state, constraints)
        if issue:
            from orchestrator.experimental_setup import SetupConflict
            raise SetupConflict(issue)
        origin = operator_followups.identity(self._state)
        held = operator_followups.checkpoint(self._state)
        run_context = {
            **origin,
            "stage": self._state.stage.value,
            "is_running": bool(self._run_task and not self._run_task.done()),
            "active_goal": self._state.active_goal,
        }
        record = {
            "schema": "operator_runtime_followup.v1",
            "followup_id": make_event_id(),
            "status": "queued",
            "review_checkpoint": held,
            "delivery": "review_reply" if held or constraints.get("orchestrator_action") else "note",
            "specimen_id": origin["specimen_id"],
            "message": message,
            "goal": goal or self._state.active_goal,
            "session_id": session_id or self._planning_session_id or "",
            "run_id": self._state.run_id,
            "experiment_id": self._state.experiment_id,
            "loop_id": self._state.loop_count,
            "stage_at_submit": self._state.stage.value,
            "target_agent": target_agent,
            "target_agent_mode": str(constraints.get("live_chat_target_mode") or ""),
            "selected_agent": selected_agent,
            "selected_node": selected_node,
            "chat_mode": str(constraints.get("live_chat_mode") or "ask"),
            "operator_intent": normalize_operator_intent(message),
            "orchestrator_action": deepcopy(constraints.get("orchestrator_action"))
                if isinstance(constraints.get("orchestrator_action"), dict) else None,
            "run_context": run_context,
            "transcript_message_id": user_entry.get("message_id") if isinstance(user_entry, dict) else "",
            "transcript_index": user_entry.get("transcript_index") if isinstance(user_entry, dict) else None,
            "created_at": now,
        }
        queue = self._state.run_metadata.setdefault("operator_followup_queue", [])
        queue.append(record)
        history = self._state.run_metadata.setdefault("operator_followups", [])
        if not isinstance(history, list):
            history = []
            self._state.run_metadata["operator_followups"] = history
        history.append(record)
        del history[:-200]
        self._state.run_metadata["latest_operator_followup"] = record
        return record

    async def _queue_runtime_operator_followup(
        self,
        *,
        message: str,
        goal: str | None,
        constraints: dict[str, Any],
        session_id: str | None,
        user_entry: dict[str, Any] | None = None,
        append_ack: bool = False,
    ) -> dict[str, Any]:
        record = self._operator_followup_record(
            message=message,
            goal=goal,
            constraints=constraints,
            session_id=session_id,
            user_entry=user_entry,
        )
        await self.emit_runtime_event(
            event_type="operator.followup_queued",
            message="Operator follow-up queued for Orchestrator runtime.",
            payload={
                "agent": "orchestrator",
                "node_id": record.get("stage_at_submit") or self._state.stage.value,
                "module_id": "orchestrator",
                "status": "queued",
                "operator_followup": record,
                "target_agent_id": record.get("target_agent", ""),
                "chat_mode": record.get("chat_mode", "ask"),
                "source": "live_gui_chat",
            },
        )
        if append_ack:
            await self._append_planning_message(
                {
                    "schema": "live_chat_message.v1",
                    "role": "orchestrator",
                    "message_type": "decision",
                    "content": (
                        "현재 작업은 그대로 진행합니다. 요청은 다음 단계에서 오케스트레이터가 검토합니다."
                        if record["delivery"] == "note" else
                        "실행 중 입력을 받았습니다. 현재 동작을 끊지 않고 다음 안전한 stage boundary에서 "
                        "오케스트레이터가 이 내용을 검토합니다."
                    ),
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "model": "orchestrator_supervisor",
                    "ok": True,
                    "operator_followup": record,
                    "requires_response": False,
                },
                event_type="planning_operator_followup_queued",
                message="Operator follow-up queued for active runtime.",
            )
        return record

    async def _queue_runtime_operator_followup_message(
        self,
        *,
        message: str,
        goal: str | None,
        constraints: dict[str, Any],
        session_id: str | None,
        intake_scope: dict | None = None,
        advisory: bool = False,
    ) -> dict[str, Any]:
        issue = operator_followups.submission_issue(self._state, constraints)
        if issue:
            return {"ok": False, "message": issue, "session": self.planning_snapshot()}
        now = datetime.now(timezone.utc).isoformat()
        operator_intent = normalize_operator_intent(message)
        user_entry = self._record_planning_message(
            {
                "role": "operator",
                "content": message,
                "timestamp": now,
                "goal": goal or self._state.active_goal,
                "constraints": constraints,
                "operator_intent": operator_intent,
            }
        )
        await self.emit_runtime_event(
            event_type="user_reply",
            message="Operator follow-up submitted from Live GUI while runtime was busy.",
            payload={
                "latest": user_entry,
                "session_id": session_id or self._planning_session_id or "",
                "agent_id": constraints.get("live_chat_target_resolved") or constraints.get("live_chat_target") or "orchestrator",
                "target_agent_id": constraints.get("live_chat_target_resolved") or constraints.get("live_chat_target") or "orchestrator",
                "stage": constraints.get("live_stage") or self._state.stage.value,
                "node_id": constraints.get("live_stage") or self._state.stage.value,
                "operator_intent": operator_intent,
                "chat_mode": constraints.get("live_chat_mode") or "ask",
                "source": "live_gui",
            },
        )
        if intake_scope is not None:
            current_scope = self._planning_intake_scope()
            same = (operator_followups.same_note_scope(intake_scope, current_scope)
                    if advisory else intake_scope == current_scope)
            if not same:
                return {"ok": False, "message": "Pending request changed before queue admission.", "session": self.planning_snapshot()}
        issue = operator_followups.submission_issue(self._state, constraints)
        if issue:
            return {"ok": False, "message": issue, "session": self.planning_snapshot()}
        record = await self._queue_runtime_operator_followup(
            message=message,
            goal=goal,
            constraints=constraints,
            session_id=session_id,
            user_entry=user_entry,
            append_ack=True,
        )
        return {"ok": True, "message": "Runtime follow-up queued.", "status": "queued",
                "followup_id": record["followup_id"], "session": self.planning_snapshot(session_id=session_id)}

    async def _record_planning_orchestrator_transition(
        self,
        *,
        from_stage: Stage,
        to_stage: Stage,
        payload: dict[str, Any] | None = None,
        selected_transition: dict[str, Any] | None = None,
        prepared_decision: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        result_payload = payload or {}
        decision = build_decision_record(
            state=self._state,
            stage=from_stage,
            decision="planning_route_next_stage",
            selected=to_stage.value,
            alternatives=[to_stage.value],
            reason="Live GUI planning chain selected the next graph stage.",
            authority="orchestrator",
        )
        handoff = build_orchestrator_handoff_packet(
            state=self._state,
            from_stage=from_stage,
            to_stage=to_stage,
            result_payload=result_payload,
            selected_transition=selected_transition or {"to_stage": to_stage.value, "source": "planning_chain"},
        )
        if prepared_decision and prepared_decision.get("status") == "prepared":
            handoff = deepcopy(prepared_decision["effect"])
            decision.update(decision_id=prepared_decision["decision_id"], reason=prepared_decision["reason"],
                            status="prepared", evidence_refs=deepcopy(prepared_decision["evidence_refs"]))
        self._append_orchestrator_metadata("orchestrator_decision_register", decision)
        self._append_orchestrator_metadata("orchestrator_handoff_packets", handoff)
        self._state.run_metadata["latest_orchestrator_decision"] = decision
        self._state.run_metadata["latest_orchestrator_handoff"] = handoff
        mission_contract = build_mission_contract(state=self._state)
        orchestration_plan = self._build_orchestration_plan()
        self._state.run_metadata["mission_contract"] = mission_contract
        self._state.run_metadata["latest_mission_contract"] = mission_contract
        self._append_orchestrator_metadata("orchestration_plans", orchestration_plan, limit=20)
        self._state.run_metadata["latest_orchestration_plan"] = orchestration_plan
        await self.emit_runtime_event(
            event_type="orchestrator.decision",
            message=f"Orchestrator planning route {from_stage.value} -> {to_stage.value}",
            payload={
                "agent": "orchestrator",
                "node_id": from_stage.value,
                "module_id": "orchestrator",
                "decision": decision,
                "handoff_packet": handoff,
                "status": "ok",
            },
        )
        return decision, handoff

    def subscribe(self, queue_size: int = 200) -> asyncio.Queue[dict[str, Any]]:
        """Create a new event subscription queue."""
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=queue_size)
        self._event_queues.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        """Remove event subscription queue."""
        self._event_queues.discard(queue)
