"""Run the remaining planning stages in graph order."""

from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import datetime, timezone
from typing import Any
from copy import deepcopy
from orchestrator.state import Mode, Stage
from app.control.contracts import step_with_scheduled_retries
from app.workcell_timing import record_step
from utils.test_mode_execution_profiles import completed_device_preflight


def _verified_skill_handoff(data, report, result, packet, utm):
    """Skill flows provide direct completion evidence instead of a legacy decision field."""
    review = report.get("llm_workflow_review")
    eligibility = data.get("handoff_eligibility")
    gate = data.get("guardian_gate")
    if any(row.get(key) for row in (data, report, result, packet, utm)
           for key in ("warnings", "hardware_alert", "hardware_alerts", "failure_code", "error", "blocking_reason",
                       "requires_response", "requires_human_approval", "requires_operator_input",
                       "pending_operator_input", "safe_stop_recommended")):
        return False
    return (data.get("verified") is True
            and result.get("ok") is True and result.get("status") == "verified_complete"
            and result.get("parse_ok") is True and not result.get("failure_code")
            and report.get("status") == "skill_step_complete" and report.get("blocking_reasons") == []
            and not report.get("decision") and isinstance(review, dict) and review.get("accepted") is True
            and isinstance(eligibility, dict) and eligibility.get("eligible") is True
            and isinstance(gate, dict) and gate.get("decision") == "allow" and gate.get("ok_for_next_stage") is True
            and packet.get("status") == "ready_for_analysis" and packet.get("ready_for_analysis") is True
            and packet.get("validated") is True and utm.get("validated") is True and utm.get("status") == "ready"
            and bool(utm.get("sha256")) and utm["sha256"] == packet.get("sha256"))


class PlanningLoopTail:
    async def _run_planning_loop_tail(
        self,
        experiment_spec: dict[str, Any],
        *,
        cycle_index: int = 1,
        total_cycles: int = 1,
        resume_stage: Stage | None = None,
        pause_before_equipment: bool = False,
        pause_after_equipment: bool = False,
        placement_followup: str = "",
        disposal_session: str = "",
        pause_after_analysis: bool = False,
        pause_after_knowledge: bool = False,
        pause_after_bo: bool = False,
        pending_design: asyncio.Task | None = None,
        printer_release=None,
    ) -> dict[str, Any]:
        """Continue Live GUI handoff through the configured LangGraph runtime after Specimen."""
        original_mode = self._state.mode
        effective_mode = Mode.TEST if self._is_planning_test_spec(experiment_spec) else original_mode
        guardian_payload: dict[str, Any] = {}
        active_teleop_handoff_token = ""
        previous_label = self._planning_stage_label(Stage.SPECIMEN)
        tail_start = resume_stage if resume_stage is not None else self._planning_tail_start_stage()
        requested = [stage for stage, enabled in ((Stage.ANALYSIS, pause_after_analysis),
                     (Stage.KNOWLEDGE, pause_after_knowledge), (Stage.BO, pause_after_bo)) if enabled]
        single_stage = requested[0] if requested else None
        if single_stage and (len(requested) != 1 or tail_start != single_stage
                or effective_mode != Mode.LIVE or self._state.stage != single_stage or disposal_session
                or placement_followup or pause_before_equipment or pause_after_equipment):
            raise ValueError("Postprocessing must start at the requested live stage")
        if disposal_session and (pause_before_equipment or pause_after_equipment or placement_followup
                                 or tail_start != Stage.MANIPULATION or effective_mode != Mode.LIVE):
            raise ValueError("Only a live removal and empty-platen observation may resume")
        if pause_after_equipment and (pause_before_equipment or tail_start != Stage.EQUIPMENT):
            raise ValueError("Compression recovery can run only the equipment step")
        if tail_start is None or tail_start in {Stage.COMPLETE, Stage.ERROR}:
            self._state.stage = Stage.COMPLETE if tail_start != Stage.ERROR else Stage.ERROR
            return {
                "ok": tail_start != Stage.ERROR,
                "decision": "complete" if tail_start != Stage.ERROR else "error",
                "message": "Planning graph has no post-Specimen tail to execute.",
            }
        planning_stages = self._planning_tail_stages(tail_start)
        if not planning_stages:
            planning_stages = {tail_start}
        cycle_context = {"cycle_index": cycle_index, "total_cycles": total_cycles}

        async def halt_for_control_flag() -> dict[str, Any]:
            from utils.utm_clear_cycle import stop_pending_clear
            await stop_pending_clear(self._state, self._deps.agent_context, reason="UTM_CLEAR_OPERATOR_STOPPED")
            if self._state.emergency_stop_requested:
                reason = "emergency_stop_requested"
            elif self._state.safe_stop_requested:
                reason = "safe_stop_requested"
            else:
                reason = "stop_requested"
            self._state.stage = Stage.COMPLETE
            await self._append_planning_message(
                {
                    "role": "system",
                    "content": (
                        "SYSTEM_EVENT: WORKFLOW_HALTED\n"
                        f"reason={reason}\n"
                        f"cycle={cycle_index}\n"
                        f"total_cycles={total_cycles}"
                    ),
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "ok": True,
                    **cycle_context,
                },
                event_type="planning_handoff",
                message=f"Planning LangGraph tail halted by operator control flag: {reason}.",
                level="WARNING",
            )
            return {
                "ok": True,
                "decision": "stop",
                "message": f"Planning LangGraph handoff stopped because {reason} is set.",
            }

        if self._state.emergency_stop_requested or self._state.safe_stop_requested or self._state.stop_requested:
            return await halt_for_control_flag()

        async def planning_runtime_event(event: dict[str, Any]) -> None:
            nonlocal previous_label, guardian_payload
            await self._broadcast_event(event)
            if event.get("event_type") == "artifact.created":
                return  # Already delivered. No planning message or handoff for an artifact alias.
            from utils.vision_polling import quiet_vision_poll_event
            if quiet_vision_poll_event(self._state, event):
                return
            event_type = str(event.get("type") or event.get("event_type") or "")
            payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
            if event_type == "orchestrator.followup":
                followup = payload.get("orchestrator_followup") if isinstance(payload.get("orchestrator_followup"), dict) else {}
                if followup:
                    await self._append_planning_message(
                        {
                            "schema": "live_chat_message.v1",
                            "role": "orchestrator",
                            "message_type": "warning" if followup.get("concerns") else "decision",
                            "content": self._format_orchestrator_followup_message(followup),
                            "timestamp": datetime.now(timezone.utc).isoformat(),
                            "model": "orchestrator_supervisor",
                            "ok": followup.get("status") != "error",
                            "graph_id": event.get("graph_id", ""),
                            "orchestrator_followup": followup,
                            "requires_response": bool(followup.get("requires_response")),
                            "evidence_refs": followup.get("evidence_refs", []),
                            **cycle_context,
                        },
                        event_type="planning_orchestrator_followup",
                        level=str(event.get("level") or "INFO"),
                        message="Orchestrator supervisor follow-up streamed from LangGraph runtime.",
                    )
                return
            if event_type == "orchestrator.loop_reflection":
                reflection = payload.get("loop_reflection") if isinstance(payload.get("loop_reflection"), dict) else {}
                if reflection:
                    await self._append_planning_message(
                        {
                            "schema": "live_chat_message.v1",
                            "role": "orchestrator",
                            "message_type": "decision",
                            "content": (
                                "Orchestrator loop reflection\n"
                                f"- summary: {reflection.get('operator_visible_summary', '-')}\n"
                                f"- next: {reflection.get('next_loop_recommendation', '-')}\n"
                                f"- near_miss: {self._runtime_value(reflection.get('what_failed_or_nearly_failed'))}"
                            ),
                            "timestamp": datetime.now(timezone.utc).isoformat(),
                            "model": "orchestrator_supervisor",
                            "ok": True,
                            "graph_id": event.get("graph_id", ""),
                            "loop_reflection": reflection,
                            **cycle_context,
                        },
                        event_type="planning_orchestrator_reflection",
                        message="Orchestrator loop reflection streamed from LangGraph runtime.",
                    )
                return
            raw_stage = str(payload.get("node_id") or event.get("node_id") or "")
            try:
                stage = Stage(raw_stage)
            except ValueError:
                return
            if stage not in planning_stages:
                return

            module_runtime = self._module_runtime_for_stage(stage, payload)
            agent_name = self._planning_agent_from_payload(payload)
            if event_type == "node.started":
                await self._append_planning_message(
                    {
                        "role": "system",
                        "content": self._planning_stage_handoff_text(previous_label, stage, module_runtime),
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "ok": True,
                        "graph_id": event.get("graph_id", ""),
                        "module_runtime": module_runtime,
                        **cycle_context,
                    },
                    event_type="planning_handoff",
                    message=f"Planning LangGraph handoff to {agent_name or stage.value} started.",
                )
                return

            if event_type == "node.failed":
                await self._append_planning_message(
                    {
                        "role": "system",
                        "content": (
                            "SYSTEM_EVENT: NODE_FAILED\n"
                            f"stage={stage.value}\n"
                            f"agent={agent_name or 'unknown'}\n"
                            f"error={payload.get('error') or event.get('message') or 'unknown'}"
                        ),
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "ok": False,
                        "graph_id": event.get("graph_id", ""),
                        "module_runtime": module_runtime,
                        **cycle_context,
                    },
                    event_type="planning_handoff",
                    level="ERROR",
                    message=f"Planning LangGraph node failed at {stage.value}.",
                )
                return

            if event_type != "node.completed":
                return
            # Legacy agent_result events share the node.completed envelope even
            # for failed attempts. The failure was already broadcast; do not
            # publish a success chat/plot or raise a secondary rendering error.
            if payload.get("status") in {"error", "failed", "blocked"}:
                return
            data = payload.get("result") if isinstance(payload.get("result"), dict) else {}
            if not data:
                return

            if stage == Stage.BO:
                lhs_visualization = self._lhs_visualization_from_result({"data": data})
                if lhs_visualization:
                    await self.emit_lhs_visualization(lhs_visualization, source="planning_langgraph")
                visualization = self._bo_visualization_from_result(data)
                if visualization:
                    # Runtime state already owns this step. Re-emit only the
                    # notification so Live GUI hydrates its complete artifact.
                    await self.emit_bo_visualization(
                        visualization,
                        source="planning_langgraph",
                        force_event=True,
                    )
                await self._append_planning_message(
                    {
                        "role": "bo_ai",
                        "content": self._format_planning_bo_message(data),
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "model": agent_name or "bo_agent",
                        "ok": True,
                        "bo_result": data.get("bo_result", {}),
                        "graph_id": event.get("graph_id", ""),
                        "module_runtime": module_runtime,
                        **cycle_context,
                    },
                    event_type="planning_bo_result",
                    message=("BOAgent completed the final assessment." if
                                 (data.get("bo_result") or {}).get("optimization_phase") == "final_report"
                                 else "BOAgent recorded the result while other specimens are pending." if
                                 (data.get("bo_result") or {}).get("optimization_phase") == "awaiting_observations"
                                 else "BOAgent recorded the scheduled catalog measurement." if
                                 (data.get("bo_result") or {}).get("optimization_phase") == "scheduled_design"
                                 else "BOAgent completed next design recommendation through LangGraph runtime."),
                )
                previous_label = self._planning_stage_label(stage, module_runtime)
                return

            content = self._format_planning_stage_message(stage, data, str(event.get("message") or ""))
            message_payload: dict[str, Any] = {
                "role": self._planning_stage_role(stage, module_runtime),
                "content": content,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "model": agent_name or stage.value,
                "ok": True,
                "graph_id": event.get("graph_id", ""),
                "module_runtime": module_runtime,
                **cycle_context,
                stage.value: data.get(stage.value, data),
            }
            if stage == Stage.VISION:
                observation = data.get("observation") if isinstance(data.get("observation"), dict) else {}
                vision_report = data.get("vision_report") if isinstance(data.get("vision_report"), dict) else observation.get("vision_report", {}) if isinstance(observation.get("vision_report"), dict) else {}
                vision_signal = data.get("vision_signal") if isinstance(data.get("vision_signal"), dict) else observation.get("vision_signal", {}) if isinstance(observation.get("vision_signal"), dict) else {}
                message_payload["schema"] = "live_chat_message.v1"
                message_payload["message_type"] = "signal"
                message_payload["signal_id"] = vision_signal.get("signal_id", "")
                message_payload["zone_id"] = vision_signal.get("zone_id", "")
                message_payload["confidence"] = vision_signal.get("confidence", None)
                message_payload["stability_ms"] = vision_signal.get("stable_for_ms", None)
                message_payload["vision_report"] = vision_report
                message_payload["vision_signal"] = vision_signal
                message_payload["agent_signals"] = vision_report.get("signal_board", []) if isinstance(vision_report.get("signal_board"), list) else []
            if stage == Stage.EQUIPMENT:
                equipment_report = data.get("equipment_report") if isinstance(data.get("equipment_report"), dict) else {}
                equipment_result = data.get("equipment_result") if isinstance(data.get("equipment_result"), dict) else {}
                utm_packet = data.get("utm_data_ready") if isinstance(data.get("utm_data_ready"), dict) else {}
                handoff_packet = data.get("equipment_handoff") if isinstance(data.get("equipment_handoff"), dict) else {}
                runtime_execution = data.get("equipment_runtime_execution") if isinstance(data.get("equipment_runtime_execution"), dict) else {}
                runtime_projection = data.get("equipment_runtime_projection") if isinstance(data.get("equipment_runtime_projection"), dict) else {}
                decision = equipment_report.get("decision") if isinstance(equipment_report.get("decision"), dict) else {}
                bridge = equipment_report.get("bridge") if isinstance(equipment_report.get("bridge"), dict) else {}
                data_ledger = equipment_report.get("data_ledger") if isinstance(equipment_report.get("data_ledger"), dict) else equipment_report.get("data_acquisition", {}) if isinstance(equipment_report.get("data_acquisition"), dict) else {}
                message_payload.update(
                    {
                        "schema": "live_chat_message.v1",
                        "message_type": "handoff" if (decision.get("handoff_status") == "ready_for_analysis"
                            or _verified_skill_handoff(data, equipment_report, equipment_result, handoff_packet, utm_packet))
                            else "warning",
                        "command_id": equipment_result.get("sequence_id") or handoff_packet.get("sequence_id") or "",
                        "windows_host": bridge.get("bridge_url_host") or bridge.get("host") or bridge.get("provider") or "",
                        "visual_assertion": equipment_report.get("visual_verification", {}),
                        "physical_cross_check": equipment_report.get("physical_verification", {}),
                        "data_file_ref": data_ledger.get("linux_path") or handoff_packet.get("result_file") or utm_packet.get("result_file") or "",
                        "data_ledger": data_ledger,
                        "recovery": equipment_report.get("recovery", {}),
                        "handoff_packet": utm_packet or handoff_packet,
                        "equipment_report": equipment_report,
                        "equipment_result": equipment_result,
                        "equipment_runtime_execution": runtime_execution,
                        "equipment_runtime_projection": runtime_projection,
                        "evidence_refs": utm_packet.get("evidence_refs", []) if isinstance(utm_packet.get("evidence_refs"), list) else [],
                    }
                )
            if stage == Stage.GUARDIAN:
                guardian_payload = data.get("guardian", {}) if isinstance(data.get("guardian", {}), dict) else {}
            await self._append_planning_message(
                message_payload,
                event_type=f"planning_{stage.value}_result",
                message=f"{agent_name or stage.value} completed through LangGraph runtime.",
            )
            previous_label = self._planning_stage_label(stage, module_runtime)

        try:
            self._state.mode = effective_mode
            self._state.current_experiment_spec = experiment_spec
            self._state.stage = tail_start
            loop = self._new_execution_run_loop(
                interval_seconds=0.0,
                on_event=planning_runtime_event,
            )
            loop._pause_after_equipment = pause_after_equipment
            if printer_release is not None and effective_mode == Mode.LIVE:
                loop._printer_release = printer_release
            if placement_followup:
                if not pause_after_equipment:
                    raise ValueError("Observation continuation requires an equipment boundary")
                from app.compression_observation import recapture
                await recapture(self,loop,placement_followup)
            if (self._state.run_metadata.get("rs_preparation") or {}).get("after_park"):
                from app.rs_after_park import prepare
                await prepare(self)
            first_step = True
            # Polls, retries and handoffs do not consume experiment cycles.
            while True:
                if self._state.emergency_stop_requested or self._state.safe_stop_requested or self._state.stop_requested:
                    return await halt_for_control_flag()
                before_stage = self._state.stage
                if pending_design is not None and before_stage in {
                    Stage.ANALYSIS, Stage.KNOWLEDGE, Stage.BO, Stage.GUARDIAN
                }:
                    # Publish the pending coordinates before the next decision.
                    # The other virtual printer can keep running throughout.
                    await pending_design
                    pending_design = None
                if printer_release is not None and before_stage in {Stage.BO, Stage.GUARDIAN}:
                    # Only BO needs the new pending coordinates. Analysis and
                    # Knowledge can run independently of fabrication.
                    await printer_release.settle()
                if "result_continuation" in self._state.run_metadata:
                    from app.result_continuation import STAGES
                    if before_stage.value not in STAGES:
                        raise ValueError("Unexpected device or design stage in result continuation")
                if pause_before_equipment and before_stage == Stage.EQUIPMENT:
                    self._state.is_paused = True
                    message = "작업자 요청에 따라 UTM 시험 시작 전 대기 중입니다."
                    await self._append_planning_message(
                        {"role": "system", "content": message, "ok": True, **cycle_context},
                        event_type="planning_equipment_hold", message=message)
                    return {"ok": True, "decision": "paused_before_equipment", "message": message}
                if before_stage == Stage.EQUIPMENT:
                    from app.transfer_recheck import before_equipment
                    try:
                        await before_equipment(self)
                    except Exception as exc:
                        self._state.is_paused = True
                        message = f"이송 재검토가 완료되지 않아 시험을 보류했습니다. {type(exc).__name__} {exc}"
                        await self._append_planning_message(
                            {"role": "system", "content": message, "ok": False, **cycle_context},
                            event_type="planning_transfer_hold", message=message, level="ERROR")
                        return {"ok": False, "decision": "transfer_review_required", "message": message}
                from utils.vision_polling import vision_poll_pending
                was_clear_poll = vision_poll_pending(self._state)
                if pause_after_equipment and before_stage != Stage.EQUIPMENT:
                    raise ValueError("Equipment boundary changed")
                if disposal_session:
                    from app.qm_disposal import step_allowed, finished, current_clear
                    step_allowed(self._state, disposal_session, first_step and before_stage == Stage.MANIPULATION)
                previous_gate_id = (self._state.run_metadata.get("latest_guardian_gate") or {}).get("gate_id")
                previous_ticket_id = (self._state.run_metadata.get("workcell") or {}).get("id")
                original = self._state
                if printer_release is not None:
                    printer_release.before(before_stage)
                try:
                    with record_step(original, before_stage):
                        await step_with_scheduled_retries(self, loop)
                finally:
                    # The graph commits its transition before UI event delivery. On
                    # cancellation still save an eligible, already-completed result.
                    if (self._state is original and self._state.stage != before_stage
                            and effective_mode == Mode.LIVE and not single_stage and not disposal_session
                            and not pause_after_equipment and self._state.stage != Stage.COMPLETE
                            and not (original.stop_requested or original.safe_stop_requested or original.emergency_stop_requested)):
                        from app.result_continuation import after_transition
                        await after_transition(self, before_stage, cycle_index=cycle_index, total_cycles=total_cycles)
                if single_stage:
                    if self._state.emergency_stop_requested or self._state.safe_stop_requested or self._state.stop_requested:
                        return await halt_for_control_flag()
                    self._state.is_paused = True
                    name = single_stage.value
                    agent = self._state.agent_status.get(f"{name}_agent")
                    done = bool(agent and agent.success is True and agent.run_id == self._state.run_id
                                and agent.loop_id == self._state.loop_count and self._state.stage not in {Stage.ERROR, single_stage})
                    return {"ok": done, "decision": f"{name}_completed" if done else f"{name}_review_required"}
                if disposal_session:
                    if self._state.emergency_stop_requested or self._state.safe_stop_requested or self._state.stop_requested:
                        return await halt_for_control_flag()
                    if (self._state.stage != Stage.VISION or self._state.is_paused
                            or current_clear(self._state).get("state") != "waiting"):
                        self._state.is_paused = True
                        done = finished(self._state, disposal_session)
                        message = ("시편 폐기 후 빈 UTM 판을 확인했습니다." if done else
                                   "회수 단계가 정지했습니다. 실행 기록과 UTM 판 상태를 확인하세요.")
                        await self._append_planning_message(
                            {"role": "system", "content": message, "ok": done, **cycle_context},
                            event_type="planning_disposal_hold", message=message)
                        return {"ok": done, "decision": "disposal_verified" if done else "disposal_review_required"}
                if pause_after_equipment:
                    self._state.is_paused = True
                    if self._state.emergency_stop_requested or self._state.safe_stop_requested or self._state.stop_requested:
                        return await halt_for_control_flag()
                    from utils.utm_clear_cycle import current_clear, matches
                    result = self._state.run_metadata.get("equipment_result") or {}
                    done = (matches(self._state, result) and result.get("ok") is True
                            and result.get("status") == "verified_complete"
                            and current_clear(self._state).get("state") == "requested"
                            and self._state.stage == Stage.MANIPULATION)
                    message = ("압축시험 결과 확인 완료. 회수 전 대기 중입니다." if done else
                               "압축시험 단계에서 멈췄습니다. 결과와 승인 상태를 확인하세요.")
                    await self._append_planning_message(
                        {"role":"system","content":message,"ok":done,**cycle_context},
                        event_type="planning_compression_hold",message=message)
                    return {"ok":done,"decision":"paused_after_equipment" if done else "equipment_review_required",
                            "message":message}
                guardian_wait = self._state.run_metadata.get("guardian_recovery_wait") or {}
                if (self._state.is_paused and self._state.stage == Stage.GUARDIAN and
                        guardian_wait.get("status") == "waiting" and guardian_wait.get("run_id") == self._state.run_id
                        and guardian_wait.get("loop_id", self._state.loop_count) == self._state.loop_count):
                    if self._state.emergency_stop_requested or self._state.safe_stop_requested or self._state.stop_requested:
                        return await halt_for_control_flag()
                    return {"ok": True, "decision": "pending_guardian_review", "message": guardian_wait["reason"]}
                if not self._state.is_paused and self._state.stage not in {Stage.COMPLETE, Stage.ERROR} and (self._state.run_metadata.get("orchestrator_pending_handoff")
                        or self._state.run_metadata.get("orchestrator_waiting_entry")):
                    if self._state.emergency_stop_requested or self._state.safe_stop_requested or self._state.stop_requested:
                        return await halt_for_control_flag()
                    await asyncio.sleep(0.25)
                    continue
                from utils.vision_polling import placement_poll_pending
                placement_wait = before_stage == Stage.VISION and placement_poll_pending(self._state)
                if not was_clear_poll and not placement_wait:
                    first_step = False
                elif placement_wait:
                    # A read-only poll while the current robot execution settles
                    # is not a new experiment step. Preserve stop checks below.
                    await asyncio.sleep(0.25)
                if self._state.emergency_stop_requested or self._state.safe_stop_requested or self._state.stop_requested:
                    return await halt_for_control_flag()
                if (before_stage == Stage.EQUIPMENT and self._state.stage == Stage.ANALYSIS
                        and not self._state.is_paused and completed_device_preflight(self._state)):
                    # The standalone policy validates configuration only. No
                    # measurement, optimization point or next design exists.
                    self._state.stage = Stage.COMPLETE
                    message = "장비 사전 점검을 완료했습니다. 장비 구동과 측정이 없어 분석 및 다음 설계는 실행하지 않았습니다."
                    await self._append_planning_message(
                        {"role": "system", "content": message, "ok": True, **cycle_context},
                        event_type="planning_preflight_complete", message=message)
                    return {"ok": True, "decision": "preflight_complete", "message": message,
                            "actuation_performed": False, "ready_for_analysis": False}
                if (
                    before_stage == Stage.MANIPULATION
                    and self._state.stage not in {Stage.ERROR, Stage.COMPLETE}
                    and self._hybrid_operator_teleop_required(experiment_spec)
                ):
                    handoff = await self._wait_for_operator_teleop_handoff(
                        experiment_spec,
                        cycle_index=cycle_index,
                        total_cycles=total_cycles,
                    )
                    if handoff.get("status") != "operator_confirmed":
                        self._state.stage = Stage.ERROR
                        return {
                            "ok": False,
                            "decision": "error",
                            "failure_code": handoff.get("failure_code") or "OPERATOR_TELEOP_HANDOFF_NOT_CONFIRMED",
                            "message": "Operator teleop handoff did not complete.",
                        }
                    active_teleop_handoff_token = str(handoff.get("handoff_token") or "")
                    # A hybrid profile may be loaded on a graph revision whose
                    # manipulation edge points directly to Equipment. The
                    # operator confirmation never substitutes for UTM evidence:
                    # always route the same cycle through Vision first.
                    if self._state.stage != Stage.VISION:
                        self._state.run_metadata["operator_teleop_forced_next_stage"] = {
                            "from": self._state.stage.value,
                            "to": Stage.VISION.value,
                            "reason": "utm_vision_required_after_operator_teleop",
                            "handoff_token": active_teleop_handoff_token,
                        }
                        self._state.stage = Stage.VISION
                    continue
                if before_stage == Stage.VISION and active_teleop_handoff_token:
                    handoff_status = self._operator_teleop_handoffs.status(
                        str(self._state.run_id or ""), active_teleop_handoff_token
                    )
                    if handoff_status.get("status") == "operator_confirmed":
                        observation = (
                            self._state.run_metadata.get("latest_vision_observation")
                            if isinstance(self._state.run_metadata.get("latest_vision_observation"), dict)
                            else self._state.latest_observations
                            if isinstance(self._state.latest_observations, dict)
                            else {}
                        )
                        verification = self._utm_vision_verification_from_observation(
                            observation,
                            specimen_id=str(experiment_spec.get("specimen_id") or ""),
                        )
                        completed_handoff = self._operator_teleop_handoffs.attach_vision_verification(
                            run_id=str(self._state.run_id or ""),
                            handoff_token=active_teleop_handoff_token,
                            vision_verification=verification,
                        )
                        self._state.run_metadata["operator_teleop_handoff"] = completed_handoff
                        self._state.run_metadata["pending_operator_teleop_handoff"] = completed_handoff
                        if completed_handoff.get("status") != "confirmed":
                            self._state.stage = Stage.ERROR
                            return {
                                "ok": False,
                                "decision": "error",
                                "failure_code": completed_handoff.get("failure_code") or "UTM_VISION_VERIFICATION_FAILED",
                                "message": "Fresh UTM Vision verification failed after teleop handoff.",
                            }
                if self._state.is_paused:
                    if await self._wait_for_vision_intervention_resume():
                        continue
                    if self._state.emergency_stop_requested or self._state.safe_stop_requested or self._state.stop_requested:
                        return await halt_for_control_flag()
                    return {
                        "ok": True,
                        "decision": "pending_operator_approval",
                        "message": "Planning LangGraph tail is waiting for runtime approval.",
                    }
                if (Stage.GUARDIAN in planning_stages and before_stage == Stage.GUARDIAN) or self._state.stage in {Stage.DESIGN, Stage.COMPLETE, Stage.ERROR}:
                    break
                if before_stage == self._state.stage and not (placement_wait or was_clear_poll):
                    await asyncio.sleep(0.05)

            runtime_terminal_without_guardian = self._state.stage == Stage.COMPLETE and not guardian_payload
            gate = self._state.run_metadata.get("latest_guardian_gate") or {}
            blocked = (
                bool(gate.get("gate_id")) and gate["gate_id"] != previous_gate_id
                and gate.get("run_id") == self._state.run_id
                and gate.get("loop_id") == self._state.loop_count
                and gate.get("stage") == before_stage.value
                and gate.get("ok_for_next_stage") is False
                and (gate.get("status") == "blocked" or gate.get("decision") == "safe_stop")
            )
            stop_code = str(gate.get("reason_code") or "GUARDIAN_BLOCKED") if blocked else ""
            if self._state.stage == Stage.ERROR:
                decision = "error"
            elif runtime_terminal_without_guardian:
                # A stage-level Guardian gate may terminate the graph before the
                # Guardian node. Preserve that terminal decision instead of
                # allowing the outer test-cycle loop to restart at Design.
                decision = "stop"
            else:
                decision = guardian_payload.get("decision")
                if decision not in ("continue", "stop", "error"):
                    decision = "error"
            planned_final_stop = (
                guardian_payload.get("termination_kind") == "cycle_budget"
                and decision == "stop"
                and (effective_mode == Mode.TEST or bool(self._state.run_metadata.get("specimen_pipeline"))
                     or (effective_mode == Mode.LIVE and self._state.loop_count == total_cycles
                         and (self._state.run_metadata.get("planning_cycle_contract") or {}).get("total_cycles") == total_cycles
                         and (self._state.run_metadata.get("fixture_release") or {}).get("released") is True))
                and cycle_index >= total_cycles
            )
            if self._state.stage == Stage.ERROR or decision == "error":
                from utils.utm_clear_cycle import matches

                # A workcell hold can follow an allowed pre-gate. Only a new
                # receipt from this step can explain this particular failure.
                ticket = self._state.run_metadata.get("workcell") or {}
                origin = "RuntimeGraph"
                if blocked or (before_stage == Stage.GUARDIAN and guardian_payload.get("decision") == "error"):
                    origin = "GuardianAgent"
                elif (self._state.stage == Stage.ERROR and matches(self._state, ticket)
                      and ticket.get("id") and ticket["id"] != previous_ticket_id
                      and ticket.get("stage") == before_stage.value and ticket.get("status") == "held"):
                    origin = "Workcell"
                    stop_code = str(ticket.get("reason") or "WORKCELL_HELD")
                self._state.stage = Stage.ERROR
                await self._append_planning_message(
                    {
                        "role": "system",
                        "content": (
                            "SYSTEM_EVENT: WORKFLOW_HALTED\n"
                            f"agent={origin}\ndecision={decision}\nstage={before_stage.value}\n"
                            f"reason={stop_code}\ncycle={cycle_index}"
                        ),
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "ok": False,
                        **cycle_context,
                    },
                    event_type="planning_handoff",
                    message=f"Planning LangGraph tail halted at {before_stage.value} ({origin}): {stop_code or decision}.",
                    level="ERROR",
                )
            elif runtime_terminal_without_guardian:
                self._state.run_metadata["planning_tail_halted"] = True
                self._state.stage = Stage.COMPLETE
                await self._append_planning_message(
                    {
                        "role": "system",
                        "content": (
                            "SYSTEM_EVENT: WORKFLOW_HALTED\n"
                            "agent=RuntimeGraph\n"
                            f"decision={'guardian_blocked' if blocked else 'terminal_complete'}\n"
                            f"stage={before_stage.value}\nreason={stop_code}\ncycle={cycle_index}"
                        ),
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "ok": not blocked,
                        **cycle_context,
                    },
                    event_type="planning_handoff",
                    message="Planning LangGraph tail stopped before the final Guardian node.",
                    level="WARNING",
                )
            elif planned_final_stop or (decision == "continue" and cycle_index >= total_cycles):
                self._state.run_metadata.pop("planning_tail_halted", None)
                self._state.stage = Stage.COMPLETE
                health = guardian_payload.get("health_validation") or {}
                completion_status = "health_unconfirmed" if health.get("status") == "unknown" else "passed_guardian"
                await self._append_planning_message(
                    {
                        "role": "system",
                        "content": f"SYSTEM_EVENT: WORKFLOW_COMPLETE\nstatus={completion_status}\ncycle={cycle_index}\ntotal_cycles={total_cycles}",
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "ok": True,
                        **cycle_context,
                    },
                    event_type="planning_handoff",
                    message="Planning LangGraph tail completed.",
                )
                if effective_mode == Mode.LIVE:
                    from app.result_continuation import after_transition
                    await after_transition(self, before_stage, cycle_index=cycle_index, total_cycles=total_cycles)
                    from app.next_design import complete
                    await complete(self)
            elif decision == "stop":
                # COMPLETE is a terminal graph stage, even for a Guardian stop
                # on the final cycle. Keep that distinction in progress replies.
                self._state.run_metadata["planning_tail_halted"] = True
                self._state.stage = Stage.COMPLETE
                await self._append_planning_message(
                    {
                        "role": "system",
                        "content": f"SYSTEM_EVENT: WORKFLOW_HALTED\nagent=GuardianAgent\ndecision={decision}\ncycle={cycle_index}",
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "ok": True,
                        **cycle_context,
                    },
                    event_type="planning_handoff",
                    message="Planning LangGraph tail halted by Guardian decision.",
                    level="WARNING",
                )
            else:
                self._state.stage = Stage.DESIGN
                await self._append_planning_message(
                    {
                        "role": "system",
                        "content": f"SYSTEM_EVENT: CYCLE_COMPLETE\ncycle={cycle_index}\ntotal_cycles={total_cycles}\nstatus=next_design",
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "ok": True,
                        **cycle_context,
                    },
                    event_type="planning_handoff",
                    message="Planning LangGraph cycle completed; next design cycle queued.",
                )
            ok = decision != "error" and self._state.stage != Stage.ERROR and not blocked
            cycle = f"{cycle_index}/{total_cycles}"
            if not ok or (decision == "stop" and not planned_final_stop):
                detail = f" ({stop_code})" if stop_code else ""
                message = f"{cycle} 사이클이 {before_stage.value} 단계에서 중단됐습니다{detail}."
            else:
                message = f"Planning LangGraph handoff cycle {cycle} completed."
            return {
                "ok": ok, "decision": decision, "planned_final_stop": planned_final_stop,
                "message": message, **({"failure_code": stop_code} if stop_code else {}),
            }
        finally:
            self._state.mode = original_mode

    async def _run_specimen_guardian_tail(self, experiment_spec: dict[str, Any]) -> dict[str, Any]:
        await self._append_planning_message(
            {
                "role": "system",
                "content": "SYSTEM_EVENT: HANDOFF\nfrom=OperatorInput\nto=SpecimenMakingAgent\nstatus=retry",
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "ok": True,
            },
            event_type="planning_handoff",
            message="Planning handoff back to Specimen Making Agent started.",
        )
        specimen = await self._run_planning_specimen_stage(experiment_spec, emit_handoff=False)
        if specimen.get("pending"):
            return {"ok": True, "message": "SpecimenMakingAgent waiting for operator input."}

        constraints = experiment_spec.get("constraints") if isinstance(experiment_spec.get("constraints"), dict) else {}
        return await self._run_planning_cycle_series(
            first_spec=experiment_spec,
            design_constraints={**constraints, **experiment_spec},
            start_cycle=1,
        )

    def _build_planning_spec(
        self,
        *,
        base_spec: dict[str, Any],
        constraints: dict[str, Any],
    ) -> dict[str, Any]:
        """Bind both catalog and legacy geometry to the same experiment preferences."""
        from experiments.device_selection import bind_spec, selection
        root = self._paths.memory_root
        defaults = selection(root)
        from app.workcell_review import run_inputs
        reviewed = run_inputs(self)
        if reviewed:
            constraints = {**constraints, "experiment_devices": reviewed["experiment_devices"]}
            if "mtc_task" in reviewed:
                constraints["mtc_task"] = reviewed["mtc_task"]
        if "utm" in defaults:
            base_spec = {"equipment_profile_id": defaults["utm"], **base_spec}
        result = self._build_geometry_spec(base_spec=base_spec, constraints=constraints)
        # Design may reuse candidate metadata. An operator assessment belongs to
        # the first specimen of this request, never to a reference or BO follow-up.
        result.pop("support_removal_verified", None)
        boundary = self._state.run_metadata.get("orchestrator_planning_boundary") or {}
        if (self._state.loop_count == 0 and result.get("existing_specimen") is not True
                and result.get("candidate_id") and result.get("specimen_id")
                and str(boundary.get("key", "")).startswith(f"{self._state.run_id}:planning-design:")
                and (boundary.get("constraints") or {}).get("support_removal_verified") is True
                and constraints.get("support_removal_verified") is True):
            from orchestrator.approval_binding import fingerprint
            shape = ("candidate_id", "specimen_id", "geometry_request", "geometry_type", "specimen_size_mm",
                     "wall_thickness_mm", "cell_size_mm", "tpms_thickness", "tpms_resolution", "orientation_deg",
                     "anisotropy_ratio", "relative_density", "defect_seed", "defect_ratio", "skin_thickness_mm",
                     "top_cap_enabled", "bottom_cap_enabled", "material", "nozzle_diameter_mm", "layer_height_mm",
                     "printer_profile_id", "boundary_cleanup")
            subject = fingerprint({k: result.get(k) for k in shape})
            if boundary.setdefault("support_assessment_subject", subject) == subject:
                result["support_removal_verified"] = True
        for key in ("mtc_task", "lerobot_profile_id", "experiment_devices"):
            if key in constraints:
                result[key] = constraints[key]
            elif key in base_spec:
                result[key] = base_spec[key]
        result = bind_spec(result, root)
        if reviewed and list(result.get("specimen_size_mm") or []) != reviewed["size"]:
            raise ValueError("Workcell dimensions differ from the reviewed specimen.")
        if "mtc_task" in reviewed:
            if "schedule" in reviewed:
                route = reviewed["schedule"]["routes"][0]
                if removal := reviewed["schedule"].get("removal"):
                    from experiments.removal import issue
                    self._state.current_experiment_spec = result
                    issue(self._state, removal)
                result.update(cas_scale=reviewed["cas_scale"], fabrication_route=route,
                              active_cam_camera_key=route["camera"], printer_profile_id=route["printer"])
            result["workcell_transfer_review"] = {
                "run_id": self._state.run_id, "specimen_id": result["specimen_id"],
                "task": deepcopy(reviewed["mtc_task"]), "size": deepcopy(reviewed["size"])}
            if (reviewed.get("existing_specimen") is True and result.get("existing_specimen") is True
                    and reviewed.get("pickup_sequence") == "staged_before_start"):
                result["workcell_transfer_review"]["pickup_sequence"] = reviewed["pickup_sequence"]
        if "qm100t_trial" in reviewed:
            from agents.equipment.qm100t_cycle import planned_trial
            from utils.equipment_profiles import is_qm_profile
            if not is_qm_profile(result.get("equipment_profile_id") or "", root):
                raise ValueError("QM100T trial requires the selected QM100T profile")
            result["qm100t_trial"] = planned_trial(self._state, result, reviewed["qm100t_trial"])
            result["equipment_agentic_confirm_execute"] = True
        return result

    def _build_geometry_spec(self, *, base_spec, constraints):
        from app import planning_printer
        if constraints.get("existing_specimen") is True:
            if base_spec.get("existing_specimen") is not True or not constraints.get("mtc_task"):
                raise ValueError("Missing supplied specimen or reviewed transfer")
            policy = planning_printer.defaults(self, constraints).get("printer_selection")
            if not policy:
                raise ValueError("Review printer selection before bed positioning")
            return dict(base_spec, printer_selection=policy, printer_profile_id=constraints["printer_profile_id"])
        if "geometry_request" in base_spec:
            from app.design_geometry_bridge import planning_spec
            return planning_spec(self, base_spec, constraints)
        def pick(key: str, default: Any) -> Any:
            return constraints.get(key, base_spec.get(key, default))

        candidate_id = str(base_spec.get("candidate_id", f"cand-{self._state.loop_count + 1}"))
        size = constraints.get("specimen_size_mm", constraints.get("max_specimen_size_mm", base_spec.get("specimen_size_mm", [30.0, 30.0, 30.0])))
        if not isinstance(size, list) or len(size) != 3:
            size = [30.0, 30.0, 30.0]
        specimen_size = [float(item) for item in size]
        validated_defaults = planning_printer.defaults(self, constraints)
        test_handoff = bool(constraints.get("test_mode_autofill") or constraints.get("test_mode_llm_generated"))
        print_constraints = constraints.get("print") if isinstance(constraints.get("print"), dict) else {}
        if "start_immediately" in print_constraints:
            requested_live_start = bool(print_constraints.get("start_immediately"))
        else:
            requested_live_start = bool(pick("start_immediately_live", validated_defaults.get("start_immediately_live", True)))
        live_physical_print = self._state.mode == Mode.LIVE and not test_handoff and requested_live_start
        default_cell_size_mm = 10.0 if self._state.mode == Mode.TEST or test_handoff else 5.0
        max_print_time_min = pick("max_print_time_min", None)
        estimated_minutes = pick("expected_print_time_min", None)
        geometry_type = (
            self._normalize_planning_geometry_type(pick("geometry_type", ""))
            or self._normalize_planning_geometry_type(base_spec.get("geometry_type"))
            or (self.TEST_MODE_FIXED_GEOMETRY if self._state.mode == Mode.TEST else "gyroid")
        )
        base_geometry_type = self._normalize_planning_geometry_type(base_spec.get("geometry_type"))
        digest = hashlib.sha1(
            json.dumps(
                {
                    "candidate_id": candidate_id,
                    "geometry_type": geometry_type,
                    "size": specimen_size,
                    "run_id": self._state.run_id,
                    "cell_size_mm": pick("cell_size_mm", default_cell_size_mm),
                    "wall_thickness_mm": pick("wall_thickness_mm", 1.0),
                    "relative_density": pick("relative_density", 0.35),
                    "anisotropy_ratio": pick("anisotropy_ratio", 1.0),
                    "orientation_deg": pick("orientation_deg", 0.0),
                    "tpms_thickness": pick("tpms_thickness", base_spec.get("tpms_thickness")),
                },
                sort_keys=True,
            ).encode("utf-8")
        ).hexdigest()[:8]
        base_specimen_id = str(base_spec.get("specimen_id") or "")
        if base_specimen_id and (not base_geometry_type or base_geometry_type == geometry_type):
            specimen_id = base_specimen_id
        else:
            specimen_id = f"specimen-{candidate_id}-{geometry_type}-{digest}"
        planning_spec = {
            **base_spec,
            "specimen_placement": pick("specimen_placement", validated_defaults.get("specimen_placement", {"mode": "auto"})),
            "candidate_id": candidate_id,
            "specimen_id": specimen_id,
            "objective_type": str(pick("objective_type", "maximize_energy_absorption_per_mass")),
            "objective_direction": str(pick("objective_direction", "maximize")),
            "geometry_type": geometry_type,
            "specimen_size_mm": specimen_size,
            "cell_size_mm": float(pick("cell_size_mm", default_cell_size_mm)),
            "wall_thickness_mm": float(pick("wall_thickness_mm", 1.0)),
            "relative_density": float(pick("relative_density", 0.35)),
            "porosity": float(pick("porosity", 0.65)),
            "anisotropy_ratio": float(pick("anisotropy_ratio", 1.0)),
            "orientation_deg": float(pick("orientation_deg", 0.0)),
            "defect_seed": int(pick("defect_seed", self._state.loop_count + 1)),
            "defect_ratio": float(pick("defect_ratio", 0.0)),
            "skin_thickness_mm": float(pick("skin_thickness_mm", validated_defaults.get("skin_thickness_mm", 0.8))),
            "top_cap_enabled": bool(pick("top_cap_enabled", validated_defaults.get("top_cap_enabled", False))),
            "bottom_cap_enabled": bool(pick("bottom_cap_enabled", validated_defaults.get("bottom_cap_enabled", True))),
            "top_bottom_cap": bool(pick("top_bottom_cap", validated_defaults.get("top_bottom_cap", True))),
            "skirt_enabled": bool(pick("skirt_enabled", validated_defaults.get("skirt_enabled", False))),
            "require_flat_compression_faces": bool(
                pick(
                    "require_flat_compression_faces",
                    validated_defaults.get("require_flat_compression_faces", False),
                )
            ),
            "fdm_min_wall_thickness_mm": float(pick("fdm_min_wall_thickness_mm", 0.4)),
            "fdm_max_bridge_distance_mm": float(pick("fdm_max_bridge_distance_mm", 10.0)),
            "fdm_max_unsupported_overhang_deg": float(pick("fdm_max_unsupported_overhang_deg", 45.0)),
            "fdm_max_gyroid_wall_cell_ratio": float(pick("fdm_max_gyroid_wall_cell_ratio", 0.28)),
            "material": str(pick("material", validated_defaults.get("material", "PLA"))),
            "printer_selection": pick("printer_selection", validated_defaults.get("printer_selection")),
            "printer_profile_id": pick("printer_profile_id", validated_defaults.get("printer_profile_id", "")),
            "printer_model": str(pick("printer_model", validated_defaults["printer_model"])),
            "printer_profile": str(pick("printer_profile", validated_defaults["printer_profile"])),
            "slicer_profile_hint": str(pick("slicer_profile_hint", validated_defaults["slicer_profile_hint"])),
            "layer_height_mm": float(pick("layer_height_mm", validated_defaults["layer_height_mm"])),
            "first_layer_height_mm": float(pick("first_layer_height_mm", validated_defaults.get("first_layer_height_mm", pick("layer_height_mm", validated_defaults["layer_height_mm"])))),
            "slow_first_layer_enabled": bool(pick("slow_first_layer_enabled", validated_defaults.get("slow_first_layer_enabled", True))),
            "first_layer_speed_mm_s": float(pick("first_layer_speed_mm_s", validated_defaults.get("first_layer_speed_mm_s", 10.0))),
            "bed_temperature_c": float(pick("bed_temperature_c", validated_defaults.get("bed_temperature_c", 60.0))),
            "first_layer_bed_temperature_c": float(
                pick("first_layer_bed_temperature_c", validated_defaults.get("first_layer_bed_temperature_c", validated_defaults.get("bed_temperature_c", 60.0)))
            ),
            "nozzle_diameter_mm": float(pick("nozzle_diameter_mm", validated_defaults["nozzle_diameter_mm"])),
            "storage": str(pick("storage", validated_defaults["storage"])),
            **({"max_print_time_min": float(max_print_time_min)} if max_print_time_min is not None else {}),
            "expected_mass_g": round(float(pick("expected_mass_g", 18.0)), 3),
            "expected_volume_mm3": round(float(pick("expected_volume_mm3", 14500.0)), 3),
            **({"expected_print_time_min": round(float(estimated_minutes), 2)} if estimated_minutes is not None else {}),
            "expected_manufacturability_score": float(pick("expected_manufacturability_score", 0.82)),
            "expected_objective_proxy_score": float(pick("expected_objective_proxy_score", 0.74)),
            "generation_strategy": str(pick("generation_strategy", "planning_chat_design_agent_with_artifact_adaptation")),
            "generation_reason": str(pick("generation_reason", "Operator requested experiment execution from planning chat.")),
            "print": {
                **(
                    {
                        "storage": validated_defaults["storage"],
                        "overwrite": bool(pick("overwrite", validated_defaults.get("overwrite", True))),
                    }
                    | print_constraints
                ),
                "storage": str(pick("storage", validated_defaults["storage"])),
                "skirt_enabled": bool(pick("skirt_enabled", validated_defaults.get("skirt_enabled", False))),
                "start_immediately": bool(live_physical_print),
                "physical_intent": bool(live_physical_print),
                "confirm_physical_print": bool(live_physical_print),
                "bed_leveling": bool(
                    print_constraints.get(
                        "bed_leveling",
                        self._print_start_calibration_flags(validated_defaults)["bed_leveling"],
                    )
                ),
                "flow_cali": bool(
                    print_constraints.get(
                        "flow_cali",
                        self._print_start_calibration_flags(validated_defaults)["flow_cali"],
                    )
                ),
            },
            "ejection": {
                **(constraints.get("ejection") if isinstance(constraints.get("ejection"), dict) else {}),
                "enabled": bool((constraints.get("ejection") or {}).get("enabled",
                    (constraints.get("ejection") or {}).get("allow_ejection",
                        live_physical_print)))
                    if isinstance(constraints.get("ejection", {}), dict) else bool(live_physical_print),
            },
            "equipment_profile_id": pick("equipment_profile_id", "utm_windows_v1"),
        }
        raw_execution_policy = pick("execution_policy", None)
        normalized_execution_policy = self._normalize_execution_policy(raw_execution_policy)
        if normalized_execution_policy:
            planning_spec["execution_policy"] = normalized_execution_policy
        raw_test_mode_profile = pick("test_mode_profile", None)
        if isinstance(raw_test_mode_profile, dict):
            planning_spec["test_mode_profile"] = dict(raw_test_mode_profile)
        if test_handoff and pick("test_total_cycles", None) is not None:
            from utils.test_mode_execution_profiles import validate_total_cycles
            planning_spec["test_total_cycles"] = validate_total_cycles(pick("test_total_cycles", None))
        explicit_top_cap = "top_cap_enabled" in constraints or "top_cap_enabled" in base_spec
        explicit_bottom_cap = "bottom_cap_enabled" in constraints or "bottom_cap_enabled" in base_spec
        explicit_legacy_cap = "top_bottom_cap" in constraints or "top_bottom_cap" in base_spec
        if explicit_top_cap or explicit_bottom_cap:
            planning_spec["top_cap_enabled"] = bool(planning_spec.get("top_cap_enabled", False))
            planning_spec["bottom_cap_enabled"] = bool(planning_spec.get("bottom_cap_enabled", False))
        elif explicit_legacy_cap:
            legacy_cap = bool(planning_spec.get("top_bottom_cap", validated_defaults.get("top_bottom_cap", True)))
            planning_spec["top_cap_enabled"] = False
            planning_spec["bottom_cap_enabled"] = legacy_cap
        elif test_handoff:
            # Direct test-series seeds can precede Design admission. Match the
            # cap-free test surface before BO reads the first specimen.
            planning_spec["top_cap_enabled"] = False
            planning_spec["bottom_cap_enabled"] = False
        else:
            planning_spec["top_cap_enabled"] = bool(validated_defaults.get("top_cap_enabled", False))
            planning_spec["bottom_cap_enabled"] = bool(validated_defaults.get("bottom_cap_enabled", True))
        planning_spec["top_bottom_cap"] = bool(planning_spec["top_cap_enabled"] or planning_spec["bottom_cap_enabled"])
        if planning_spec["top_bottom_cap"]:
            planning_spec["skin_thickness_mm"] = max(0.2, float(planning_spec.get("skin_thickness_mm") or 0.8))
            planning_spec["require_flat_compression_faces"] = bool(
                planning_spec.get("require_flat_compression_faces", False)
                and planning_spec["top_cap_enabled"]
                and planning_spec["bottom_cap_enabled"]
            )
        else:
            planning_spec["skin_thickness_mm"] = 0.0
            planning_spec["require_flat_compression_faces"] = False
        if geometry_type == "gyroid":
            from mcp_tools.tpms_geometry import tpms_thickness_level, relative_density_for_wall
            from utils.gyroid_contract import BOUNDS, validate_candidate
            for key in BOUNDS:
                value = pick(key, None)
                if value is not None:
                    planning_spec[key] = value
            validate_candidate(planning_spec)
            planning_spec["tpms_surface"] = str(pick("tpms_surface", planning_spec.get("tpms_surface", "gyroid")))
            planning_spec["relative_density"] = relative_density_for_wall(planning_spec["wall_thickness_mm"], planning_spec["cell_size_mm"])
            planning_spec["porosity"] = 1.0 - planning_spec["relative_density"]
            planning_spec["gyroid_parameterization"] = "wall_cell_v1"
            if "boundary_cleanup" in constraints:
                if type(constraints["boundary_cleanup"]) is not bool:
                    raise ValueError("boundary_cleanup must be boolean")
                planning_spec["boundary_cleanup"] = constraints["boundary_cleanup"]
            planning_spec["tpms_thickness"] = tpms_thickness_level(wall_thickness_mm=planning_spec["wall_thickness_mm"], cell_size_mm=planning_spec["cell_size_mm"], relative_density=planning_spec["relative_density"])
            planning_spec["tpms_resolution"] = int(pick("tpms_resolution", planning_spec.get("tpms_resolution", 72)))
            planning_spec["printability_mode"] = str(pick("printability_mode", planning_spec.get("printability_mode", "fdm_closed_shell")))
        # Preserve Live GUI test-mode handoff markers across the DesignAgent
        # adaptation step so SpecimenMakingAgent can request the printer path.
        passthrough_keys = (
            "test_mode_autofill",
            "test_mode_llm_generated",
            "printer_test_path",
            "test_printer_path",
            "printer_bridge_mode",
            "printer_test_mode",
            "test_printer_transport",
            "allow_test_printer_live",
            "allow_test_equipment_live",
            "equipment_agentic_confirm_execute",
            "equipment_profile_id",
        )
        for key in passthrough_keys:
            if key in constraints:
                planning_spec[key] = constraints[key]
            elif key in base_spec:
                planning_spec[key] = base_spec[key]
        # Design adaptation intentionally rebuilds conservative print defaults.
        # Re-apply a selected test-mode profile afterwards so its executable
        # printer/ejection contract is not silently downgraded to preflight.
        selected_test_path = self._specimen_printer_path(planning_spec)
        if test_handoff and selected_test_path and isinstance(planning_spec.get("test_mode_profile"), dict):
            planning_spec = self._apply_specimen_printer_choice_to_spec(
                planning_spec,
                selected_test_path,
            )
        return planning_spec
