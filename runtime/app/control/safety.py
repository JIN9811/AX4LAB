"""Stop, reset and recovery with the existing PLC and safety-source checks."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any
from logging_system.run_trace import RunTrace
from orchestrator.state import Mode, Stage
from orchestrator.supervisor import build_orchestrator_control_plane_snapshot
from policies.guardian_gate import tool_requires_action_shield
from app.planning_display import PLANNING_RESUME_CONTEXT_KEY
from app.control.contracts import (
    ACTIVE_SAFETY_SOURCES_KEY,
    EMERGENCY_STOP_INTERRUPTED_RUNTIME_KEY,
    GUI_ESTOP_SAFETY_SOURCE,
    PLC_RECOVERABLE_SAFETY_SOURCES,
    PLC_RECOVERY_SOURCES,
    PLC_SAFETY_SOURCE,
    RUNTIME_TERMINAL_SAFETY_SOURCE,
    _execution_entry,
)


def _withdraw_printer_watch(owner):
    if getattr(owner, "_armed_print", None):
        from app.device_recovery import withdraw
        withdraw(owner)


class ControllerSafety:
    async def stop(self) -> dict[str, Any]:
        """Request stop for active run."""
        self._state.stop_requested = True
        self._test_scenario.cancel()
        self._test_input_revision += 1
        replay_stop = await asyncio.to_thread(self._stop_managed_replay, reason="operator_stop")
        _withdraw_printer_watch(self)
        self._cancel_operator_teleop_handoffs(reason="operator_stop")
        if self._run_task and not self._run_task.done():
            self._state.stage = Stage.COMPLETE
            self._run_task.cancel()
            try:
                await self._run_task
            except asyncio.CancelledError:
                pass
            await self._emit_control_event("run_stop", "Stop requested by operator (forced cancel)")
            await self._emit_control_event("run_complete", "Run finished in stage=complete")
            self._last_completed_trace = self._trace.snapshot()
        if not self._planning_handoff_active():
            from app.workcell_release import finish
            finish(self)
        return {"ok": bool(replay_stop.get("ok")), "message": "Stop requested", "replay_stop": replay_stop}

    async def safe_stop(self) -> dict[str, Any]:
        """Request safe stop for active run."""
        self._state.safe_stop_requested = True
        self._test_scenario.cancel()
        self._test_input_revision += 1
        replay_stop = await asyncio.to_thread(self._stop_managed_replay, reason="operator_safe_stop")
        _withdraw_printer_watch(self)
        self._cancel_operator_teleop_handoffs(reason="operator_safe_stop")
        await self._emit_control_event(
            "run_safe_stop",
            "Safe stop requested by operator",
            {"status": "safe_stop_requested", "control": "safe_stop", "operator_action": True},
            level="WARNING",
        )
        return {"ok": bool(replay_stop.get("ok")), "message": "Safe stop requested", "state": self._state.model_dump(mode="json"), "replay_stop": replay_stop}

    def _stop_managed_replay(self, *, reason: str, **details: Any) -> dict[str, Any]:
        """Stop replay only; no fallback to a recording or policy session."""
        try:
            return self._deps.agent_context.tools.call("lerobot.replay.stop", {
                "mode": self._state.mode.value, "runtime_mode": self._state.mode.value,
                "reason": reason, **details,
            })
        except Exception as exc:
            return {"ok": False, "tool": "lerobot.replay.stop", "status": "FAILED",
                    "failure_code": "LEROBOT_REPLAY_STOP_FAILED", "message": str(exc)}

    async def _cancel_active_runtime_task(self, *, stage: Stage | None = Stage.COMPLETE) -> None:
        """Cancel active run/planning tasks without changing non-control state."""
        if self._run_task and not self._run_task.done():
            if stage is not None:
                self._state.stage = stage
            if self._run_task is not asyncio.current_task():
                self._run_task.cancel()
                try:
                    await self._run_task
                except asyncio.CancelledError:
                    pass
        if self._planning_handoff_task and not self._planning_handoff_task.done():
            if stage is not None:
                self._state.stage = stage
            self._planning_handoff_task.cancel()
            try:
                await self._planning_handoff_task
            except asyncio.CancelledError:
                pass
            self._planning_handoff_task = None

    def _active_safety_sources(self) -> dict[str, dict[str, Any]]:
        """Return the mutable, JSON-safe active E-STOP source register."""
        sources = self._state.run_metadata.get(ACTIVE_SAFETY_SOURCES_KEY)
        if not isinstance(sources, dict):
            sources = {}
            self._state.run_metadata[ACTIVE_SAFETY_SOURCES_KEY] = sources
        return sources

    def _record_safety_source(self, source: str, details: dict[str, object] | None) -> bool:
        sources = self._active_safety_sources()
        is_new = source not in sources
        previous = sources.get(source)
        first_latched_at = previous.get("latched_at") if isinstance(previous, dict) else None
        sources[source] = {
            "source": source,
            "details": dict(details or {}),
            "latched_at": first_latched_at or datetime.now(timezone.utc).isoformat(),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        return is_new

    def _emergency_recovery_rejection(self, failure_code: str, message: str) -> dict[str, Any]:
        return {
            "ok": False,
            "failure_code": failure_code,
            "message": message,
            "state": self._state.model_dump(mode="json"),
        }

    @staticmethod
    def _valid_planning_resume_context(context: Any) -> bool:
        if not isinstance(context, dict) or context.get("kind") != "planning_cycle_series":
            return False
        cycle_index = context.get("cycle_index")
        total_cycles = context.get("total_cycles")
        interrupted_stage = str(context.get("interrupted_stage") or "").strip()
        return (
            isinstance(cycle_index, int)
            and not isinstance(cycle_index, bool)
            and cycle_index >= 1
            and isinstance(total_cycles, int)
            and not isinstance(total_cycles, bool)
            and total_cycles >= cycle_index
            and interrupted_stage not in {"", Stage.IDLE.value, Stage.COMPLETE.value, Stage.ERROR.value}
            and isinstance(context.get("current_spec"), dict)
            and isinstance(context.get("design_constraints"), dict)
        )

    def _plc_idle_resume_without_context_allowed(self) -> bool:
        """Allow a bounded PLC resume only when no runtime was interrupted."""
        active_sources = set(self._active_safety_sources())
        return (
            PLC_SAFETY_SOURCE in active_sources
            and active_sources <= {PLC_SAFETY_SOURCE, GUI_ESTOP_SAFETY_SOURCE}
            and not bool(self._state.run_metadata.get(EMERGENCY_STOP_INTERRUPTED_RUNTIME_KEY))
            and not (self._run_task and not self._run_task.done())
            and not self._planning_handoff_active()
        )

    def _authorize_emergency_recovery(
        self,
        *,
        source: str,
        transaction_id: str | None,
    ) -> dict[str, Any] | None:
        if self._emergency_stops_in_progress:
            return self._emergency_recovery_rejection("EMERGENCY_STOP_IN_PROGRESS", "Emergency stop is still in progress.")
        active_sources = self._active_safety_sources()
        plc_recovery = source in PLC_RECOVERY_SOURCES
        if PLC_SAFETY_SOURCE in active_sources and not plc_recovery:
            return self._emergency_recovery_rejection(
                "PLC_PHYSICAL_RECOVERY_REQUIRED",
                "PLC-originated E-STOP requires the physical PLC recovery handshake.",
            )
        if plc_recovery and not str(transaction_id or "").strip():
            return self._emergency_recovery_rejection(
                "PLC_TRANSACTION_REQUIRED",
                "PLC recovery requires a transaction ID.",
            )

        if plc_recovery:
            release_sources = set(active_sources) & set(PLC_RECOVERABLE_SAFETY_SOURCES)
        elif set(active_sources) == {RUNTIME_TERMINAL_SAFETY_SOURCE}:
            release_sources = {RUNTIME_TERMINAL_SAFETY_SOURCE}
        else:
            release_sources = {source}
        remaining_sources = set(active_sources) - release_sources
        if remaining_sources:
            return self._emergency_recovery_rejection(
                "ACTIVE_SAFETY_SOURCE_REMAINS",
                f"E-STOP remains latched by: {', '.join(sorted(remaining_sources))}.",
            )
        for released_source in release_sources:
            active_sources.pop(released_source, None)
        return None

    def _plc_physical_safety_evidence(self) -> dict[str, object]:
        """Derive fail-closed recovery evidence from bounded runtime/device records."""
        metadata = self._state.run_metadata if isinstance(self._state.run_metadata, dict) else {}
        raw_records = metadata.get("tool_call_records")
        records = raw_records if isinstance(raw_records, list) else []
        latest_by_call: dict[str, dict[str, Any]] = {}
        for index, item in enumerate(records[-200:]):
            if not isinstance(item, dict):
                continue
            call_id = str(item.get("call_id") or item.get("record_id") or f"record-{index}")
            latest_by_call[call_id] = item

        active_statuses = {"requested", "started", "running", "active", "executing", "in_progress", "modified"}
        active_command_ids: list[str] = []
        uncertain_command_ids: list[str] = []
        for call_id, record in latest_by_call.items():
            tool = str(record.get("tool") or "")
            if not tool_requires_action_shield(tool):
                continue
            statuses = {
                str(record.get(field) or "").strip().lower()
                for field in ("status", "result_status")
            }
            statuses.discard("")
            failure_code = str(record.get("failure_code") or "").strip().upper()
            if statuses & active_statuses:
                active_command_ids.append(call_id)
            elif statuses & {"failed", "error"} or any(
                token in failure_code
                for token in ("UNKNOWN", "UNCERTAIN", "TIMEOUT", "NO_ACK", "DISCONNECT")
            ):
                uncertain_command_ids.append(call_id)

        unsafe_device_health: dict[str, str] = {}
        unsafe_tokens = (
            "critical",
            "unknown",
            "uncertain",
            "unreachable",
            "disconnected",
            "offline",
            "failed",
            "error",
        )
        for device, raw_health in sorted((self._state.device_health or {}).items()):
            health = str(raw_health or "unknown")
            if any(token in health.lower() for token in unsafe_tokens):
                unsafe_device_health[str(device)] = health

        if active_command_ids:
            return {
                "ok": False,
                "failure_code": "PLC_PHYSICAL_COMMAND_ACTIVE",
                "active_command_ids": sorted(active_command_ids),
                "uncertain_command_ids": sorted(uncertain_command_ids),
                "unsafe_device_health": unsafe_device_health,
            }
        if unsafe_device_health:
            return {
                "ok": False,
                "failure_code": "PLC_DEVICE_HEALTH_UNSAFE",
                "active_command_ids": [],
                "uncertain_command_ids": sorted(uncertain_command_ids),
                "unsafe_device_health": unsafe_device_health,
            }
        if uncertain_command_ids:
            return {
                "ok": False,
                "failure_code": "PLC_DEVICE_EFFECT_UNRESOLVED",
                "active_command_ids": [],
                "uncertain_command_ids": sorted(uncertain_command_ids),
                "unsafe_device_health": {},
            }
        return {
            "ok": True,
            "failure_code": None,
            "active_command_ids": [],
            "uncertain_command_ids": [],
            "unsafe_device_health": {},
        }

    def request_plc_fast_stop(self, details: dict[str, object]) -> dict[str, object]:
        """Stop rollout work and request task cancellation from the PLC monitor thread."""
        replay_stop = self._stop_managed_replay(reason="plc_emergency_stop", emergency_source=PLC_SAFETY_SOURCE)
        cancelled_tasks: list[str] = []
        seen_tasks: set[int] = set()
        for task_name, task in (
            ("run", self._run_task),
            ("planning_handoff", self._planning_handoff_task),
        ):
            if task is None or task.done() or id(task) in seen_tasks:
                continue
            seen_tasks.add(id(task))
            try:
                task.get_loop().call_soon_threadsafe(task.cancel)
                cancelled_tasks.append(task_name)
            except RuntimeError:
                continue

        payload = {
            "mode": self._state.mode.value,
            "runtime_mode": self._state.mode.value,
            "reason": "plc_emergency_stop",
            "emergency_source": PLC_SAFETY_SOURCE,
            "plc_details": dict(details),
        }
        try:
            rollout_stop = self._deps.agent_context.tools.call(
                "lerobot.rollout.stop",
                payload,
            )
        except Exception as exc:
            rollout_stop = {
                "ok": False,
                "tool": "lerobot.rollout.stop",
                "status": "FAILED",
                "failure_code": "PLC_ROLLOUT_STOP_FAILED",
                "message": str(exc),
            }
        return {
            "ok": bool(rollout_stop.get("ok")) and bool(replay_stop.get("ok")),
            "source": PLC_SAFETY_SOURCE,
            "cancel_requested": cancelled_tasks,
            "rollout_stop": rollout_stop,
            "replay_stop": replay_stop,
        }

    async def emergency_stop(
        self,
        source: str = "gui",
        details: dict[str, object] | None = None,
    ) -> dict[str, Any]:
        """Immediately stop active runtime and latch E-STOP recovery controls."""
        self._emergency_stops_in_progress += 1
        try:
            return await self._latch_emergency_stop(source, details)
        finally:
            self._emergency_stops_in_progress -= 1

    async def _latch_emergency_stop(self, source: str, details: dict[str, object] | None) -> dict[str, Any]:
        clean_source = str(source or "gui").strip() or "gui"
        runtime_was_active = bool(
            (self._run_task and not self._run_task.done())
            or self._planning_handoff_active()
        )
        is_new_source = self._record_safety_source(clean_source, details)
        already_latched = self._state.emergency_stop_requested
        self._state.emergency_stop_requested = True
        self._state.stop_requested = True
        self._state.safe_stop_requested = False
        self._state.is_paused = False
        self._test_scenario.cancel()
        self._test_input_revision += 1
        self._cancel_operator_teleop_handoffs(reason=f"emergency_stop:{clean_source}")
        if not already_latched:
            self._state.run_metadata[EMERGENCY_STOP_INTERRUPTED_RUNTIME_KEY] = runtime_was_active
            resume_context = self._capture_planning_resume_context(reason="emergency_stop")
        replay_stop = await asyncio.to_thread(self._stop_managed_replay, reason=f"emergency_stop:{clean_source}")
        _withdraw_printer_watch(self)
        if already_latched:
            return {
                "ok": True,
                "message": "Emergency stop already latched",
                "replay_stop": replay_stop,
                "idempotent": not is_new_source,
                "state": self._state.model_dump(mode="json"),
            }
        await self._cancel_active_runtime_task(stage=Stage.COMPLETE)
        await self._emit_control_event(
            "run_emergency_stop",
            "Emergency stop requested by operator (immediate runtime cancel)",
            {
                "status": "emergency_stop_requested",
                "control": "emergency_stop",
                "operator_action": True,
                "source": clean_source,
                "details": dict(details or {}),
                "resume_available": bool(resume_context),
                "resume_context": {
                    "cycle_index": resume_context.get("cycle_index"),
                    "total_cycles": resume_context.get("total_cycles"),
                    "interrupted_stage": resume_context.get("interrupted_stage"),
                } if resume_context else {},
            },
            level="ERROR",
        )
        await self._emit_control_event("run_complete", "Run finished in stage=complete after emergency stop", level="WARNING")
        self._last_completed_trace = self._trace.snapshot()
        return {"ok": bool(replay_stop.get("ok")), "message": "Emergency stop requested", "state": self._state.model_dump(mode="json"), "replay_stop": replay_stop}

    def _reset_orchestrator_decision_layer(self) -> None:
        """Start E-STOP recovery with an empty active decision layer."""
        metadata = self._state.run_metadata
        metadata["orchestrator_decision_register"] = []
        for key in (
            "latest_guardian_decision",
            "latest_guardian_gate_decision",
            "latest_guardian_gate",
            "latest_loop_reflection",
            "latest_orchestrator_decision",
            "latest_orchestrator_handoff",
        ):
            metadata.pop(key, None)

        control_plane = metadata.get("latest_orchestrator_control_plane")
        if not isinstance(control_plane, dict):
            control_plane = build_orchestrator_control_plane_snapshot(state=self._state)
        else:
            control_plane = dict(control_plane)
            decision_register = control_plane.get("decision_register")
            decision_register = dict(decision_register) if isinstance(decision_register, dict) else {}
            decision_register.update(
                {
                    "decision_count": 0,
                    "blocked_count": 0,
                    "latest_decision": {},
                    "items": [],
                }
            )
            control_plane["decision_register"] = decision_register
            control_plane["latest_loop_reflection"] = {}
        metadata["latest_orchestrator_control_plane"] = control_plane

    async def plc_recovery_readiness(self, command: str) -> dict[str, object]:
        """Validate Controller state before the PLC acknowledges recovery."""
        clean_command = str(command or "").strip().lower()
        if clean_command not in {"resume", "reset"}:
            return {"ok": False, "failure_code": "PLC_INVALID_RECOVERY_COMMAND"}
        if not self._state.emergency_stop_requested:
            return {"ok": False, "failure_code": "PLC_ESTOP_NOT_ACTIVE"}
        if self._emergency_stops_in_progress:
            return {"ok": False, "failure_code": "EMERGENCY_STOP_IN_PROGRESS"}
        if clean_command == "resume" and self._emergency_approval_hold():
            return {"ok": False, "failure_code": "EXECUTION_APPROVAL_REQUIRED"}
        active_sources = set(self._active_safety_sources())
        if not active_sources & set(PLC_RECOVERABLE_SAFETY_SOURCES):
            return {"ok": False, "failure_code": "PLC_PHYSICAL_RECOVERY_NOT_ACTIVE"}
        if active_sources - set(PLC_RECOVERABLE_SAFETY_SOURCES):
            return {"ok": False, "failure_code": "ACTIVE_SAFETY_SOURCE_REMAINS"}
        if (self._run_task and not self._run_task.done()) or self._planning_handoff_active():
            return {"ok": False, "failure_code": "PLC_RUNTIME_STILL_ACTIVE"}
        physical_safety = self._plc_physical_safety_evidence()
        if not physical_safety["ok"]:
            return {
                "ok": False,
                "failure_code": physical_safety["failure_code"],
                "physical_safety": physical_safety,
            }
        if (
            clean_command == "resume"
            and not self._valid_planning_resume_context(
                self._state.run_metadata.get(PLANNING_RESUME_CONTEXT_KEY)
            )
            and not self._plc_idle_resume_without_context_allowed()
        ):
            return {"ok": False, "failure_code": "PLC_RESUME_CONTEXT_UNAVAILABLE"}
        return {"ok": True, "failure_code": None, "physical_safety": physical_safety}

    def _emergency_approval_hold(self) -> bool:
        # Cancellation moves an interrupted stage to COMPLETE. Its pending
        # approvals must still be checked before releasing any safety source.
        from app.resume_routing import execution_approval_hold
        context = self._state.run_metadata.get(PLANNING_RESUME_CONTEXT_KEY)
        interrupted = context.get("interrupted_stage") if isinstance(context, dict) else None
        return bool(execution_approval_hold(self, stage=Stage(interrupted or self._state.stage)))

    @_execution_entry
    async def emergency_resume(
        self,
        source: str = "gui",
        transaction_id: str | None = None,
    ) -> dict[str, Any]:
        """Clear E-STOP latch while preserving the current session and transcript."""
        if self._emergency_approval_hold():
            return self._emergency_recovery_rejection("EXECUTION_APPROVAL_REQUIRED", "An execution review remains open.")
        clean_source = str(source or "gui").strip() or "gui"
        resume_context = self._state.run_metadata.get(PLANNING_RESUME_CONTEXT_KEY)
        if (
            clean_source in PLC_RECOVERY_SOURCES
            and str(transaction_id or "").strip()
            and not self._valid_planning_resume_context(resume_context)
            and not self._plc_idle_resume_without_context_allowed()
        ):
            return self._emergency_recovery_rejection(
                "PLC_RESUME_CONTEXT_UNAVAILABLE",
                "PLC Resume requires a saved valid planning checkpoint.",
            )
        rejection = self._authorize_emergency_recovery(
            source=clean_source,
            transaction_id=transaction_id,
        )
        if rejection is not None:
            return rejection
        self._state.emergency_stop_requested = False
        self._state.stop_requested = False
        self._state.safe_stop_requested = False
        self._state.is_paused = False
        self._state.run_metadata.pop(EMERGENCY_STOP_INTERRUPTED_RUNTIME_KEY, None)
        self._reset_orchestrator_decision_layer()
        resume_payload: dict[str, Any] = {"started": False, "reason": "no_resume_context"}
        if isinstance(resume_context, dict):
            if self._runtime_followup_is_active({}):
                resume_payload = {"started": False, "reason": "planning_handoff_already_active"}
            else:
                task = asyncio.create_task(self._resume_planning_handoff_from_context(dict(resume_context)))
                self._set_planning_handoff_task(task)
                resume_payload = {
                    "started": True,
                    "cycle_index": int(resume_context.get("cycle_index") or 1),
                    "total_cycles": int(resume_context.get("total_cycles") or 1),
                    "interrupted_stage": str(resume_context.get("interrupted_stage") or ""),
                }
        await self._emit_control_event(
            "run_emergency_resume",
            "Emergency stop latch cleared; runtime can continue from the current session",
            {
                "status": "resumed",
                "control": "emergency_resume",
                "operator_action": True,
                "source": clean_source,
                "transaction_id": transaction_id,
                "resume": resume_payload,
            },
            level="WARNING",
        )
        return {"ok": True, "message": "Emergency stop latch cleared", "resume": resume_payload, "state": self._state.model_dump(mode="json")}

    async def emergency_reset(
        self,
        source: str = "gui",
        transaction_id: str | None = None,
    ) -> dict[str, Any]:
        """Reset runtime/controller state to the same shape as a fresh server start."""
        clean_source = str(source or "gui").strip() or "gui"
        rejection = self._authorize_emergency_recovery(
            source=clean_source,
            transaction_id=transaction_id,
        )
        if rejection is not None:
            return rejection
        self._cancel_operator_teleop_handoffs(reason="emergency_reset")
        await self._cancel_active_runtime_task(stage=None)
        from app.workcell_release import finish
        finish(self, abandoned=True)
        self._reset_planning_transcript()
        self._trace = RunTrace(max_events=int(self._deps.system_config.get("event_buffer_size", 300)))
        self._logger_bundle = self._new_logger_bundle()
        self._state = self._new_state(mode=Mode(self._deps.system_config.get("default_mode", "test")))
        self._last_completed_trace = []
        self._planning_messages = []
        self._planning_message_total = 0
        # The old conversation was closed before rotating the logger. Bind the
        # new setup and transcript to the same run as the fresh review journal.
        self._canonical_planning_transcript_path = self._logger_bundle.run_dir / "live_planning_transcript.jsonl"
        self._planning_session_id = None
        self._planning_bootstrapped = False
        # Shared by GUI and PLC reset paths; retire display replay, not saved logs.
        self.telemetry_reset_at_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
        await self._emit_control_event(
            "run_emergency_reset",
            "Emergency reset completed; runtime state returned to fresh-server defaults",
            {
                "status": "reset",
                "control": "emergency_reset",
                "operator_action": True,
                "source": clean_source,
                "transaction_id": transaction_id,
            },
            level="WARNING",
        )
        return {"ok": True, "message": "Emergency reset complete", "state": self._state.model_dump(mode="json")}
