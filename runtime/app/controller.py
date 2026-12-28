"""
File purpose:
- Central runtime controller connecting API controls, run loop, logs, and event streams.

Key classes/functions:
- MainController

Inputs/outputs:
- Input: control commands (start/pause/stop), mode toggles, run goal updates
- Output: live state snapshots and streamed events for web GUI

Dependencies:
- asyncio
- orchestrator.run_loop.RunLoop
- logging_system.run_trace.RunTrace

Modification guide:
- Safe places to edit: control command behavior and event payload shape
- Risky places to edit: run lifecycle and concurrent task handling
- Related files: app/main.py, app/bootstrap.py
"""

from __future__ import annotations

import asyncio
from copy import deepcopy
from orchestrator.run_loop import RunLoop
import inspect
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from itertools import islice
from pathlib import Path
from typing import Any
from agents.base_agent import AgentContext
from app.live_presentation import pin_presentation
from logging_system.logger_factory import LoggerBundle, build_logger_bundle
from logging_system.run_trace import RunTrace
from orchestrator.runtime_defaults import TEST_MODE_LOOP_CYCLES as DEFAULT_TEST_MODE_LOOP_CYCLES
from orchestrator.state import Mode, OrchestratorState, Stage
from orchestrator.supervisor import (
    build_mission_contract,
    build_orchestration_plan,
    build_orchestrator_control_plane_snapshot,
)
from utils.research_objective import has_research_goal
from utils.ids import make_event_id, make_experiment_id, make_run_id, run_purpose
from utils.runtime_paths import current_paths
from utils.operator_teleop_handoff import OperatorTeleopHandoffRegistry
from app.planning_display import (
    PlanningDisplay,
    PLANNING_RESUME_CONTEXT_KEY,
    PLANNING_TRANSCRIPT_MEMORY_LIMIT,
)
from app.control.contracts import (
    ACTIVE_SAFETY_SOURCES_KEY,
    ControllerDeps,
    EMERGENCY_STOP_INTERRUPTED_RUNTIME_KEY,
    GUI_ESTOP_SAFETY_SOURCE,
    PLANNING_TRANSCRIPT_MAX_PAGE_LIMIT,
    PLANNING_TRANSCRIPT_PAGE_LIMIT,
    PLC_RECOVERABLE_SAFETY_SOURCES,
    PLC_RECOVERY_SOURCES,
    PLC_SAFETY_SOURCE,
    PlanningModuleApprovalPending,
    RUNTIME_TERMINAL_SAFETY_SOURCE,
    _execution_entry,
    _reserve_run_start,
)
from app.control.defaults import ControlDefaults
from app.control.incidents import IncidentHandling
from app.control.events import RuntimeEvents
from app.control.artifacts import WorkspaceArtifacts
from app.control.visualization import PlanningVisualization
from app.control.setup import PlanningSetup
from app.control.transcript import PlanningTranscript
from app.control.interventions import OperatorInterventions
from app.control.safety import ControllerSafety
from app.control.dialogue import PlanningDialogue
from app.control.handoff import PlanningHandoff
from app.control.prompts import PlanningPrompts
from app.control.design_inputs import DesignInputs
from app.control.cycles import CycleContracts
from app.control.design import DesignHandoff
from app.control.specimen import SpecimenPlanning
from app.control.printer_wait import PrinterCompletion
from app.control.routes import PlanningRoutes
from app.control.loop_tail import PlanningLoopTail
from app.control.geometry import PlanningGeometry
from app.control.models import ModelLifecycle


class MainController(
    PlanningDisplay,
    ControlDefaults,
    IncidentHandling,
    RuntimeEvents,
    WorkspaceArtifacts,
    PlanningVisualization,
    PlanningSetup,
    PlanningTranscript,
    OperatorInterventions,
    ControllerSafety,
    PlanningDialogue,
    PlanningHandoff,
    PlanningPrompts,
    DesignInputs,
    CycleContracts,
    DesignHandoff,
    SpecimenPlanning,
    PrinterCompletion,
    PlanningRoutes,
    PlanningLoopTail,
    PlanningGeometry,
    ModelLifecycle,
):
    """Stateful controller for orchestrator execution and event fanout."""

    TEST_MODE_FIXED_GEOMETRY = "gyroid"
    TEST_MODE_LOOP_CYCLES = DEFAULT_TEST_MODE_LOOP_CYCLES
    TRANSIENT_PRINTER_COMMUNICATION_FAILURE_CODES = {
        "BAMBU_MQTT_REPORT_TIMEOUT",
        "BAMBU_MQTT_REPORT_NOT_FRESH",
    }
    TRANSIENT_PRINTER_COMMUNICATION_STATUSES = {
        "preprint_communication_failed",
        "communication_timeout",
    }
    PRINTER_COMPLETION_TRANSIENT_FAILURE_LIMIT = 30
    CLOSED_LOOP_FREE_SHAPE_KEYS = {
        "candidate_id",
        "specimen_id",
        "cell_size_mm",
        "wall_thickness_mm",
        "relative_density",
        "porosity",
        "anisotropy_ratio",
        "orientation_deg",
        "defect_seed",
        "defect_ratio",
        "tpms_thickness",
        "expected_mass_g",
        "expected_volume_mm3",
        "expected_print_time_min",
        "expected_manufacturability_score",
        "expected_objective_proxy_score",
        "generation_strategy",
        "generation_reason",
        "validation_warnings",
        "candidate_pool_summary",
        "prior_results_summary",
        "failure_memory_summary",
        "model_note",
    }

    def __init__(self, deps: ControllerDeps) -> None:
        self._deps = deps
        self._paths = deps.paths or current_paths()
        self._test_mode_execution_profiles_path = (deps.paths or current_paths()).memory_root / "test_mode_execution_profiles.json"
        self._operator_teleop_handoffs = OperatorTeleopHandoffRegistry()
        self._trace = RunTrace(max_events=int(deps.system_config.get("event_buffer_size", 300)))
        self._event_queues: set[asyncio.Queue[dict[str, Any]]] = set()
        self._run_task: asyncio.Task[None] | None = None
        self._admitting_execution = False
        self._emergency_stops_in_progress = 0
        self._run_starting = False
        self._active_graph_id = "atr_closed_loop"
        self._active_graph_config_path: Path | None = None
        self._experiment_selection: dict[str, str] | None = None
        self._deps.agent_registry.bind_activation(
            lambda: {row["owner"] for row in self._planning_setup_catalog().bindings()}
        )

        self._logger_bundle = self._new_logger_bundle()
        self._state = self._new_state(mode=Mode(deps.system_config.get("default_mode", "test")))
        self._last_completed_trace: list[dict[str, Any]] = []
        self._planning_messages: list[dict[str, Any]] = []
        self._planning_message_total = 0
        self._planning_session_id: str | None = None
        self._planning_bootstrapped = False
        self._planning_request_lock = asyncio.Lock()
        self._error_resume_lock = asyncio.Lock()
        from app.test_scenario import TestScenarioInput
        self._test_scenario = TestScenarioInput(self)
        self._test_input_revision = 0
        self._planning_handoff_task: asyncio.Task[dict[str, Any]] | None = None
        self._vllm_transition_task: asyncio.Task[dict[str, Any]] | None = None
        self._vision_specimen_retry_locks: dict[str, asyncio.Lock] = {}
        self._vision_intervention_resume_event = asyncio.Event()
        self._terminal_error_notifier: Callable[[dict[str, object]], Awaitable[object]] | None = None
        self._plc_safety_status_provider: Callable[[], object] | None = None
        self._deps.agent_context.on_model_call = self._on_model_call
        self._deps.agent_context.on_tool_event = self._on_tool_event
        self._deps.agent_context.emit_execution_event = self._emit_agent_execution_event
        if isinstance(self._deps.agent_context, AgentContext):
            self._deps.agent_context.owner_current_state = lambda: self._state
        self._lhs_publication_lock = asyncio.Lock()
        # Optional presentation-only sink. It must never await or execute controls.
        self.review_event_sink = None

    def _new_logger_bundle(self, purpose: str = "planning") -> LoggerBundle:
        if hasattr(self, "_state"):
            from app.planning_recovery import close_review
            close_review(self, reset=not getattr(self, "_research_checkpoint_token", None))
        run_id = make_run_id(purpose)
        return build_logger_bundle(
            run_id=run_id,
            run_root=self._deps.run_root,
            logging_config=self._deps.logging_config,
        )

    def _new_state(self, mode: Mode) -> OrchestratorState:
        return OrchestratorState(
            run_id=self._logger_bundle.run_dir.name,
            experiment_id=make_experiment_id(),
            active_session_id=self._logger_bundle.run_dir.name,
            mode=mode,
            stage=Stage.IDLE,
            active_goal="",
            device_health={},
            run_metadata=self._runtime_profile(),
            retry_counters={},
            fault_injection={"fault": "none", "stage": ""},
        )

    def _research_goal_rejection(self) -> dict[str, Any] | None:
        if not has_research_goal(self._state.active_goal):
            return {"ok": False, "status": "blocked", "failure_code": "RESEARCH_GOAL_REQUIRED",
                    "message": "Define the research objective in Chat before starting an experiment."}
        return None

    def _runtime_profile(self) -> dict[str, Any]:
        """Return active backend/model metadata from the shared AgentContext."""
        if hasattr(self._deps.agent_context, "runtime_profile"):
            profile = self._deps.agent_context.runtime_profile()
            self._deps.runtime_profile.clear()
            self._deps.runtime_profile.update(profile)
            return dict(profile)
        return dict(self._deps.runtime_profile)

    def _ensure_orchestrator_supervisor_baseline(self) -> OrchestratorState:
        """Refresh display fields without modifying a paused checkpoint's identity."""
        state = self._state
        if state.is_paused:
            state = state.model_copy(update={"run_metadata": dict(state.run_metadata)})
        metadata = state.run_metadata
        mission = metadata.get("latest_mission_contract") if isinstance(metadata.get("latest_mission_contract"), dict) else {}
        plan = metadata.get("latest_orchestration_plan") if isinstance(metadata.get("latest_orchestration_plan"), dict) else {}
        from orchestrator.route_projection import experiment
        current = experiment(state)
        stale_mission = (mission.get("run_id") != state.run_id or mission.get("stage") != state.stage.value
                         or mission.get("experiment") != current)
        stale_plan = (plan.get("run_id") != state.run_id or plan.get("current_stage") != state.stage.value
                      or plan.get("experiment") != current)
        if stale_mission:
            mission = build_mission_contract(state=state)
            state.run_metadata["mission_contract"] = mission
            state.run_metadata["latest_mission_contract"] = mission
        if stale_plan:
            plan = self._build_orchestration_plan()
            plans = state.run_metadata.get("orchestration_plans")
            if not isinstance(plans, list):
                plans = []
            if not plans or plans[-1].get("plan_id") != plan.get("plan_id"):
                plans = [*plans, plan]
            state.run_metadata["orchestration_plans"] = plans[-20:]
            state.run_metadata["latest_orchestration_plan"] = plan
        control_plane = metadata.get("latest_orchestrator_control_plane") if isinstance(metadata.get("latest_orchestrator_control_plane"), dict) else {}
        stale_control_plane = (
            stale_plan or stale_mission or control_plane.get("run_id") != state.run_id
            or control_plane.get("stage") != state.stage.value
            or control_plane.get("route_state", {}).get("next_recommended_stage") != plan.get("next_recommended_stage")
        )
        if stale_control_plane:
            state.run_metadata["latest_orchestrator_control_plane"] = build_orchestrator_control_plane_snapshot(
                state=state,
                mission_contract=mission,
                orchestration_plan=plan,
            )
        return state

    def _resolve_graph_config_path(self, value: str | Path | None) -> Path | None:
        """Resolve serialized graph handoffs once, independently of process CWD."""
        if not value:
            return None
        path = Path(value)
        return path if path.is_absolute() else (self._paths.repository_root / path).resolve()

    def select_experiment(self, graph, path, reference, digest):
        """Enter a new, empty planning session. Caller verifies idle and graph identity."""
        self._logger_bundle = self._new_logger_bundle()
        self._state = self._new_state(self._state.mode)
        self._trace = RunTrace(max_events=int(self._deps.system_config.get("event_buffer_size", 300)))
        self._reset_planning_transcript()
        self._planning_session_id = self._state.active_session_id
        self._canonical_planning_transcript_path = self._logger_bundle.run_dir / "live_planning_transcript.jsonl"
        self._planning_bootstrapped = False
        self._owner_catalog_run_id = None
        self.bind_planning_graph(graph, path, reference, digest)

    def bind_planning_graph(self, graph, path, reference, digest):
        """Attach an already verified graph to this draft. No execution or approval."""
        self._active_graph_id = graph.id
        self._active_graph_config_path = path
        self._experiment_selection = dict(reference) if reference is not None else None
        package = graph.metadata.get("experimental_package") or {}
        self._selected_experiment_name = package.get("display_name") or graph.name
        self._state.run_metadata["runtime_graph"] = {
            "graph_id": graph.id, "graph_hash": digest, "graph_version": graph.version,
            "config_path": str(path), "primary": graph.id == "atr_closed_loop",
            **({"experiment": dict(reference)} if reference is not None else {}),
        }

    def _active_graph_module_root(self) -> Path:
        """Resolve module root for the active graph config path."""
        if self._state.run_metadata.get("reviewed_run") and getattr(self, "_reviewed_graph_module_root", None):
            return self._reviewed_graph_module_root
        if self._active_graph_config_path is None or getattr(self, "_experiment_selection", None):
            return self._paths.runtime_root / "graphs"
        graph_dir = Path(self._active_graph_config_path).resolve().parent
        return graph_dir.parent if graph_dir.name == "configs" else graph_dir

    def _build_orchestration_plan(self) -> dict[str, Any]:
        """Use frozen module declarations during a run and the active graph for a draft."""
        if getattr(self, "_owner_catalog_run_id", None) == self._state.run_id:
            catalog = getattr(self, "_execution_owner_catalog", None)
            if catalog is None:
                # A restored layout can be viewed before the archived modules
                # are available. Do not infer a route from another graph.
                return build_orchestration_plan(state=self._state, route_override=[])
        else:
            from agents.core.orchestrator.capabilities import OwnerCatalog
            graph = self._active_graph_config()
            if graph is None:
                return build_orchestration_plan(state=self._state, route_override=[])
            catalog = OwnerCatalog(self._deps.agent_registry, graph, graph_root=self._active_graph_module_root())
        return build_orchestration_plan(state=self._state, **catalog.plan_inputs(self._state))

    def snapshot(self) -> dict[str, Any]:
        """Return current state plus logging metadata."""
        view = self._ensure_orchestrator_supervisor_baseline()
        return {
            "state": view.model_dump(mode="json"),
            "runtime": self._runtime_profile(),
            "logs": {
                "run_dir": str(self._logger_bundle.run_dir),
                "json": str(self._logger_bundle.json_log_path),
                "summary": str(self._logger_bundle.summary_log_path),
            },
            "is_running": self._run_starting or bool(self._run_task and not self._run_task.done()) or self._planning_handoff_active(),
            "agents": self._deps.agent_registry.active_names(),
        }

    def display_snapshot(self) -> dict[str, Any]:
        """Read-only UI projection; never serialize the full experiment state."""
        graph = self._state.run_metadata.get("runtime_graph") or {}
        return {
            "run_graph": {k: graph[k] for k in ("graph_id", "graph_hash", "graph_version") if k in graph},
            "state": self._planning_state_payload(),
            "runtime": self._runtime_profile(),
            "logs": {"run_dir": str(self._logger_bundle.run_dir),
                     "json": str(self._logger_bundle.json_log_path),
                     "summary": str(self._logger_bundle.summary_log_path)},
            "is_running": self._run_starting or bool(self._run_task and not self._run_task.done()) or self._planning_handoff_active(),
            "agents": self._deps.agent_registry.active_names(),
        }

    def recent_events(self, *, run_id: str | None = None, limit: int | None = None) -> list[dict[str, Any]]:
        """Select a window before allocating detached display payloads."""
        events = self._trace.snapshot()
        if run_id is None and limit is None:
            return [self._compact_event_for_buffer(event) for event in events]
        matches = (event for event in reversed(events) if run_id is None or event.get("run_id") == run_id)
        window = [self._compact_event_for_buffer(event) for event in islice(matches, limit)]
        window.reverse()
        return window

    async def emit_runtime_event(
        self,
        *,
        event_type: str,
        message: str,
        payload: dict[str, Any] | None = None,
        level: str = "INFO",
        run_id: str | None = None,
    ) -> dict[str, Any]:
        """Emit a standard Runtime IDE event through the shared event bus."""
        payload = dict(payload or {})
        ts = datetime.now(timezone.utc).isoformat()
        state_json = self._state.model_dump(mode="json")
        event = {
            "event_id": make_event_id(),
            "run_id": run_id or self._state.run_id,
            "experiment_id": self._state.experiment_id,
            "timestamp_stage": state_json.get("stage", ""),
            "event_type": event_type,
            "level": level,
            "message": message,
            "payload": payload,
            "state": state_json,
            "ts": ts,
            "type": event_type,
            "severity": level.lower(),
            "graph_id": payload.get("graph_id", self._active_graph_id),
            "node_id": payload.get("node_id", payload.get("stage", state_json.get("stage", ""))),
            "module_id": payload.get("module_id", ""),
            "agent": payload.get("agent", ""),
            "status": payload.get("status", "ok" if level != "ERROR" else "failed"),
        }
        await self._broadcast_controller_event(event)
        return event

    def apply_runtime_approval_resolution(
        self,
        *,
        approval_id: str,
        decision: str,
        operator: str = "operator",
        note: str = "",
    ) -> dict[str, Any]:
        """Apply a Runtime IDE approval decision to the active OrchestratorState."""
        approvals = self._state.run_metadata.setdefault("runtime_approvals", {})
        if not isinstance(approvals, dict):
            approvals = {}
            self._state.run_metadata["runtime_approvals"] = approvals
        matched: dict[str, Any] | None = None
        matched_key = ""
        for key, item in approvals.items():
            if isinstance(item, dict) and str(item.get("approval_id") or "") == approval_id:
                matched = item
                matched_key = str(key)
                break
        if matched is None:
            return {"matched": False, "approval_id": approval_id, "decision": decision}

        if matched.get("status") != "pending":
            return {"matched": False, "reason": "Approval is no longer pending"}
        if matched.get("source") == "reviewed_plan":
            from app.reviewed_run import resolution
            reason = resolution(self, matched)
            if reason:
                return {"matched": False, "reason": reason}
        if matched.get("source") == "guardian_gate":
            from policies.guardian_condition import revision
            loop = self._new_execution_run_loop(interval_seconds=0, on_event=None)
            if (matched.get("stage") != self._state.stage.value
                    or matched.get("binding") != loop.approval_binding(self._state.stage)
                    or matched.get("revision") != revision(matched.get("guardian_gate") or {})):
                return {"matched": False, "reason": "Guardian route or evidence changed. Re-evaluate the condition."}
        if matched.get("source") == "module_gate":
            try:
                loop = self._new_execution_run_loop(interval_seconds=0, on_event=None)
            except (OSError, ValueError):
                return {"matched": False, "reason": "Reviewed route or registered module is no longer valid."}
            stage = Stage(matched["stage"])
            if self._state.stage != stage:
                return {"matched": False, "reason": "Approval belongs to another stage"}
            current_binding = loop.approval_binding(stage)
            if "generated_adapter" in current_binding or "generated_adapter" in (matched.get("binding") or {}):
                from orchestrator.approval_binding import generated_target_matches
                if ("generated_adapter" not in current_binding or not generated_target_matches(matched, current_binding)
                        or matched_key != matched.get("gate_key") or not loop.generated_module_is_current(stage)):
                    return {"matched": False, "reason": "Generated module or approval target changed."}
            vision_request = current_binding.get("vision_preparation")
            if decision == "approved" and vision_request and not loop.vision_preparation_is_current(vision_request):
                return {"matched": False, "reason": "Vision target changed. Review the configured cycle again."}
            if matched.get("binding") != current_binding:
                from orchestrator.approval_binding import pending_module_gate
                details = {key: matched[key] for key in (
                    "gate_key", "stage", "module_id", "agent", "safety", "title", "reason", "safety_class", "execution_id"
                ) if key in matched}
                if current_binding.get("vision_preparation"):
                    from utils.vision_cycle_runtime import APPROVAL_REASON
                    details["reason"] = APPROVAL_REASON
                loop.remember_approval_route(current_binding)
                replacement = pending_module_gate(current_binding, **details)
                approvals[matched_key] = replacement
                self._state.run_metadata["approval_blocked_stage"] = {
                    "approval_id": replacement["approval_id"], "stage": stage.value, "gate_key": matched_key}
                return {"matched": False, "reason": "Reviewed route or inputs changed. Refresh approvals."}
        normalized_decision = decision if decision in {"approved", "rejected", "cancelled"} else "cancelled"
        matched.update(
            {
                "status": normalized_decision,
                "decision": normalized_decision,
                "operator": operator,
                "note": note,
                "resolved_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        self._state.run_metadata["runtime_approvals"][matched_key] = matched
        if matched.get("source") == "guardian_gate":
            # Acknowledging a condition is not a current passing policy evaluation.
            for projection in self._state.run_metadata.get("guardian_approval_queue") or []:
                if isinstance(projection, dict) and projection.get("approval_id") == approval_id:
                    projection.update(status=normalized_decision)
            if normalized_decision != "approved":
                self._state.is_paused, self._state.stage = True, Stage.ERROR
                self._state.run_metadata["approval_rejection"] = {
                    "approval_id": approval_id, "decision": normalized_decision, "operator": operator,
                    "note": note, "gate_key": matched_key}
            return {"matched": True, "execution_gate": False, "approval_id": approval_id,
                    "decision": normalized_decision, "requires_policy_recheck": True}
        if matched.get("source") in {"operator_request", "reviewed_plan"}:
            return {"matched": True, "execution_gate": False, "approval_id": approval_id,
                    "decision": normalized_decision}
        if normalized_decision == "approved":
            if self._state.run_metadata.get("approval_blocked_stage", {}).get("approval_id") == approval_id:
                self._state.run_metadata.pop("approval_blocked_stage", None)
            from app.resume_routing import _guardian_resume_hold
            self._state.is_paused = bool(_guardian_resume_hold(self)) or bool(self._active_safety_sources()) or any(
                getattr(self._state, key) for key in ("stop_requested", "safe_stop_requested", "emergency_stop_requested"))
        else:
            self._state.is_paused = False
            self._state.stage = Stage.ERROR
            self._state.run_metadata["approval_rejection"] = {
                "approval_id": approval_id,
                "decision": normalized_decision,
                "operator": operator,
                "note": note,
                "gate_key": matched_key,
            }
        return {"matched": True, "approval_id": approval_id, "decision": normalized_decision, "gate_key": matched_key}

    async def switch_inference_backend(self, backend: str) -> dict[str, Any]:
        """Switch active inference backend for future agent/model calls."""
        try:
            self._apply_inference_backend(backend)
        except Exception as exc:
            return {"ok": False, "message": str(exc), "snapshot": self.snapshot()}
        profile = self._runtime_profile()
        await self._broadcast_event(
            {
                "event_id": f"evt-backend-{profile.get('backend', {}).get('name', 'unknown')}",
                "run_id": self._state.run_id,
                "experiment_id": self._state.experiment_id,
                "event_type": "backend_switch",
                "level": "INFO",
                "message": f"Inference backend switched to {profile.get('backend', {}).get('label', backend)}",
                "payload": {"runtime": profile},
                "state": self._state.model_dump(mode="json"),
            }
        )
        return {"ok": True, "message": "Inference backend switched.", "snapshot": self.snapshot()}

    async def _emit_control_event(self, event_type: str, message: str, payload: dict[str, Any] | None = None, level: str = "INFO") -> None:
        """Emit auditable control-plane events for GUI/runtime action tracking."""
        state_json = self._state.model_dump(mode="json")
        event_payload = dict(payload or {})
        event_payload.setdefault("source", "controller")
        event_payload.setdefault("stage", state_json.get("stage", ""))
        await self._broadcast_controller_event(
            {
                "event_id": make_event_id(),
                "run_id": self._state.run_id,
                "experiment_id": self._state.experiment_id,
                "timestamp_stage": state_json.get("stage", ""),
                "event_type": event_type,
                "level": level,
                "message": message,
                "payload": event_payload,
                "state": state_json,
                "ts": datetime.now(timezone.utc).isoformat(),
                "type": event_type,
                "severity": level.lower(),
                "graph_id": event_payload.get("graph_id", self._active_graph_id),
                "node_id": event_payload.get("node_id", event_payload.get("stage", state_json.get("stage", ""))),
                "module_id": event_payload.get("module_id", ""),
                "agent": event_payload.get("agent", ""),
                "status": event_payload.get("status", "ok" if level != "ERROR" else "failed"),
            }
        )

    def _new_execution_run_loop(
        self,
        *,
        interval_seconds: float,
        on_event: Callable[[dict[str, Any]], Any] | None,
        run_orchestrator_before_design: bool | None = None,
    ) -> RunLoop:
        """Build every controller loop from the current run's pinned owner modules."""
        catalog = self._run_owner_catalog()
        return RunLoop(
            state=self._state,
            owner_catalog=catalog,
            is_current_state=lambda state: state is self._state,
            planning_publication=self._resume_design_publication,
            decision_settings=deepcopy(self._execution_orchestrator_settings),
            module_configs=deepcopy(self._execution_module_configs),
            graph_review=getattr(self, "_execution_graph_review", {}),
            agent_registry=self._deps.agent_registry,
            orchestrator_agent_name=self._deps.orchestrator_agent_name,
            ctx=self._deps.agent_context,
            logger=self._logger_bundle.logger,
            max_retry_per_stage=int(self._deps.system_config.get("max_retry_per_stage", 2)),
            interval_seconds=interval_seconds,
            on_event=on_event,
            event_state_required=lambda: getattr(self, "review_event_sink", None) is not None,
            graph_config_path=self._active_graph_config_path or self._paths.runtime_root / "graphs/configs/atr_closed_loop.yaml",
            module_root=self._active_graph_module_root(),
            run_orchestrator_before_design=run_orchestrator_before_design,
        )

    async def _run_live_or_test(self) -> None:
        if self._state.run_metadata.get("reviewed_run"):
            from app.reviewed_run import check_started
            check_started(self)
        elif getattr(self, "_experiment_selection", None):
            from app.experiment_library import admit
            admit(self, self._active_graph_id, live=self._state.mode == Mode.LIVE)
        configured_interval = float(self._deps.system_config.get("loop_interval_seconds", 1.25))
        loop = self._new_execution_run_loop(
            interval_seconds=0.0 if self._state.mode == Mode.TEST else configured_interval,
            on_event=self._broadcast_event,
        )
        try:
            await loop.run()
            terminal_error = self._qualifying_terminal_error_from_trace()
            if terminal_error is not None:
                await self._escalate_terminal_error(terminal_error)
            self._last_completed_trace = self._trace.snapshot()
        except Exception as exc:
            if not (
                self._state.stop_requested
                or self._state.safe_stop_requested
                or self._state.emergency_stop_requested
                or self._state.stage == Stage.COMPLETE
            ):
                await self._escalate_terminal_error(
                    {
                        "category": "unhandled_active_run_exception",
                        "event_type": "unhandled_active_run_exception",
                        "exception_type": exc.__class__.__name__,
                        "message": str(exc),
                    }
                )
            raise
        finally:
            from app.workcell_release import finish
            finish(self)
            if not self._state.run_metadata.get("reviewed_run"):
                self._schedule_post_run_vllm_transition()

    def set_terminal_error_notifier(
        self,
        notifier: Callable[[dict[str, object]], Awaitable[object]] | None,
    ) -> None:
        """Register Task 5's optional PLC terminal-error synchronization hook."""
        if notifier is not None and not callable(notifier):
            raise TypeError("terminal error notifier must be callable")
        self._terminal_error_notifier = notifier

    def set_plc_safety_status_provider(self, provider: Callable[[], object] | None) -> None:
        """Register the singleton PLC service status used as a new-run interlock."""
        if provider is not None and not callable(provider):
            raise TypeError("PLC safety status provider must be callable")
        self._plc_safety_status_provider = provider

    def plc_runtime_identity(self) -> dict[str, str]:
        """Return non-secret run/session identity for PLC audit records."""
        return {
            "run_id": str(self._state.run_id or ""),
            "session_id": str(self._state.active_session_id or ""),
        }

    async def _plc_service_start_rejection(self) -> dict[str, Any] | None:
        provider = self._plc_safety_status_provider
        if provider is None:
            return None
        try:
            status = provider()
            if inspect.isawaitable(status):
                status = await status
        except Exception as exc:
            return {
                "ok": False,
                "status": "blocked",
                "failure_code": "PLC_SERVICE_SAFETY_STATUS_UNAVAILABLE",
                "message": f"PLC safety status is unavailable: {exc}",
                "active_safety_sources": [],
                "state": self._state.model_dump(mode="json"),
            }
        if not isinstance(status, dict):
            return {
                "ok": False,
                "status": "blocked",
                "failure_code": "PLC_SERVICE_SAFETY_STATUS_UNAVAILABLE",
                "message": "PLC safety status provider returned invalid evidence.",
                "active_safety_sources": [],
                "state": self._state.model_dump(mode="json"),
            }

        sources = sorted(
            str(source)
            for source in status.get("active_estop_sources", [])
            if str(source).strip()
        )
        transaction = status.get("transaction") if isinstance(status.get("transaction"), dict) else {}
        phase = str(transaction.get("phase") or "")
        safety_state = str(status.get("safety_state") or "")
        service_latched = bool(sources) or safety_state in {
            "estop_latched",
            "handshake_asserted",
            "release_observed",
        } or phase in {
            "validated",
            "acknowledged",
            "release_observed",
            "release_observed_recovery_required",
            "recovery_required",
        }
        if not service_latched:
            return None
        return {
            "ok": False,
            "status": "blocked",
            "failure_code": "PLC_SERVICE_SAFETY_LATCH_ACTIVE",
            "message": "A new run cannot start while the PLC service retains a safety latch.",
            "active_safety_sources": sources,
            "plc_failure_code": status.get("failure_code"),
            "state": self._state.model_dump(mode="json"),
        }

    def _qualifying_terminal_error_from_trace(self) -> dict[str, object] | None:
        """Classify only abnormal terminal run evidence that requires E-STOP."""
        if self._state.stage not in {Stage.ERROR, Stage.COMPLETE}:
            return None
        for event in reversed(self._trace.snapshot()):
            event_type = str(event.get("event_type") or event.get("type") or "").strip().lower()
            severity = str(event.get("severity") or event.get("level") or "").strip().lower()
            payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
            hardware_alert = payload.get("hardware_alert") if isinstance(payload.get("hardware_alert"), dict) else {}
            failure_code = str(
                payload.get("failure_code") or hardware_alert.get("failure_code") or ""
            ).strip().upper()
            message = str(event.get("message") or payload.get("message") or "")
            retry_policy = payload.get("retry_policy")

            category = ""
            if (
                event_type == "fatal_error"
                and isinstance(retry_policy, dict)
                and "exceeded retry budget" in message.lower()
            ):
                category = "retry_exhausted_agent_exception"
            elif event_type in {"hardware.alert", "hardware_alert"} and severity == "critical":
                category = "critical_hardware_failure"
            elif event_type in {"unknown_physical_device_state", "physical_device_state_unknown"} or failure_code in {
                "UNKNOWN_PHYSICAL_DEVICE_STATE",
                "PHYSICAL_DEVICE_STATE_UNKNOWN",
            }:
                category = "unknown_physical_device_state"
            elif event_type in {"safety_violation", "safety_interlock_violation"} or (
                "SAFETY" in failure_code and ("VIOLATION" in failure_code or "INTERLOCK" in failure_code)
            ):
                category = "safety_violation"
            elif (
                "process" in event_type
                and ("exit" in event_type or "terminated" in event_type)
                and (
                    "unexpected" in event_type
                    or str(payload.get("status") or "").strip().lower() in {"unexpected", "failed", "error"}
                )
            ):
                category = "unexpected_physical_process_exit"

            if category:
                return {
                    "category": category,
                    "event_type": event_type,
                    "failure_code": failure_code or None,
                    "message": message,
                    "event": dict(event),
                }
        return None

    async def _escalate_terminal_error(self, details: dict[str, object]) -> None:
        """Latch locally before best-effort synchronization to an optional PLC service."""
        payload = {
            **dict(details),
            "run_id": self._state.run_id,
            "stage": self._state.stage.value,
            "occurred_at": datetime.now(timezone.utc).isoformat(),
        }
        self._state.run_metadata["latest_terminal_error"] = payload
        await self.emergency_stop(source="runtime_terminal_error", details=payload)
        notifier = self._terminal_error_notifier
        if notifier is None:
            return
        try:
            await notifier(payload)
        except Exception as exc:
            self._state.run_metadata["terminal_error_notification_failure"] = {
                "exception_type": exc.__class__.__name__,
                "message": str(exc),
                "occurred_at": datetime.now(timezone.utc).isoformat(),
            }

    async def _run_replay(self) -> None:
        if not self._last_completed_trace:
            await self._broadcast_event(
                {
                    "event_id": "evt-replay-empty",
                    "event_type": "replay_empty",
                    "message": "No previous run to replay.",
                    "payload": {},
                    "state": self._state.model_dump(mode="json"),
                }
            )
            self._state.stage = Stage.COMPLETE
            return
        for event in self._last_completed_trace:
            replay_event = dict(event)
            replay_event["event_type"] = "replay_event"
            await self._broadcast_event(replay_event)
            await asyncio.sleep(0.15)
        self._state.stage = Stage.COMPLETE
        await self._broadcast_event(
            {
                "event_id": "evt-replay-done",
                "event_type": "replay_complete",
                "message": "Replay finished.",
                "payload": {},
                "state": self._state.model_dump(mode="json"),
            }
        )

    @_reserve_run_start
    @_execution_entry
    async def start(
        self,
        *,
        mode: Mode,
        goal: str | None = None,
        backend: str | None = None,
        fault: str = "none",
        fault_stage: str = "",
        graph_id: str = "atr_closed_loop",
        graph_config_path: str | Path | None = None,
        graph_hash: str = "",
        graph_version: str = "",
        graph_version_id: str = "",
        graph_version_path: str = "",
    ) -> dict[str, Any]:
        """Start a new run if idle."""
        if self._runtime_followup_is_active({}) or self._planning_request_lock.locked():
            return {"ok": False, "message": "Run already active."}
        revision = self._test_input_revision
        plc_rejection = await self._plc_service_start_rejection()
        if plc_rejection is not None:
            return plc_rejection
        active_safety_sources = sorted(self._active_safety_sources())
        if self._state.emergency_stop_requested or active_safety_sources:
            return {
                "ok": False,
                "status": "blocked",
                "failure_code": "SAFETY_LATCH_ACTIVE",
                "message": "A new run cannot start while an emergency safety latch is active.",
                "active_safety_sources": active_safety_sources,
                "state": self._state.model_dump(mode="json"),
            }

        try:
            self._apply_inference_backend(backend)
        except Exception as exc:
            return {"ok": False, "message": str(exc)}
        self._cancel_pending_vllm_transition()

        setup_store, setup_proposals = self._capture_pending_setup()
        if mode != Mode.REPLAY:
            setup_rejection = await self._setup_admission_rejection(self._retained_setup_hold())
            if setup_rejection is not None:
                return setup_rejection
        if revision != self._test_input_revision or self._state.emergency_stop_requested or self._active_safety_sources():
            return {"ok": False, "status": "blocked", "message": "Control changed during admission."}
        from app.experiment_library import admission_hold
        if hold := admission_hold(self, graph_id, live=mode == Mode.LIVE):
            return hold
        self._active_graph_id = graph_id or "atr_closed_loop"
        self._active_graph_config_path = self._resolve_graph_config_path(graph_config_path)
        self._trace = RunTrace(max_events=int(self._deps.system_config.get("event_buffer_size", 300)))
        self._logger_bundle = self._new_logger_bundle(run_purpose(mode.value))
        self._state = self._new_state(mode=mode)
        self._state.run_metadata["runtime_graph"] = {
            "graph_id": self._active_graph_id,
            "config_path": str(self._active_graph_config_path or ""),
            "primary": self._active_graph_id == "atr_closed_loop",
            "graph_hash": graph_hash,
            "graph_version": graph_version,
            "graph_version_id": graph_version_id,
            "graph_version_path": graph_version_path,
        }
        if self._experiment_selection:
            self._state.run_metadata["runtime_graph"]["experiment"] = dict(self._experiment_selection)
        if goal:
            self._state.active_goal = goal
        self._state.fault_injection = {"fault": fault, "stage": fault_stage}
        setup_rejection = await self._setup_admission_rejection(
            await self._activate_captured_setup(setup_store, setup_proposals))
        if setup_rejection is not None:
            return setup_rejection

        if mode != Mode.REPLAY:
            if (mode == Mode.TEST and self._active_graph_id == "atr_closed_loop" and not setup_proposals
                    and not self._experiment_selection and not self._state.current_experiment_spec):
                # New standalone test runs share the workspace's bounded edge
                # cleanup and planning's uncapped test body from the first point.
                # Never retrofit a saved, Live, or reviewed request.
                self._state.run_metadata["test_design_preset"] = {
                    "boundary_cleanup": True, "bottom_cap_enabled": False,
                    "top_cap_enabled": False, "top_bottom_cap": False, "skin_thickness_mm": 0.0,
                }
            if setup_proposals:
                try:
                    self._state.current_experiment_spec = self._reviewed_run_inputs(
                        self._state.current_experiment_spec or {}, direct=True)
                except ValueError as exc:
                    return {"ok": False, "status": "blocked", "failure_code": "SETTINGS_PLAN_CONFLICT", "message": str(exc)}
            goal_rejection = self._research_goal_rejection()
            if goal_rejection is not None:
                return goal_rejection
            if rejection := self._bind_direct_test_cycles():
                return rejection
            pin_presentation(self)

        await self.emit_runtime_event(
            event_type="run.created",
            message=f"Run created in mode={mode.value}",
            payload={
                "graph_id": self._active_graph_id,
                "node_id": self._state.stage.value,
                "status": "created",
                "mode": mode.value,
                "goal": self._state.active_goal,
                "graph_config_path": str(self._active_graph_config_path or ""),
                "graph_hash": graph_hash,
                "graph_version": graph_version,
                "graph_version_id": graph_version_id,
                "graph_version_path": graph_version_path,
            },
        )

        if revision != self._test_input_revision or self._state.emergency_stop_requested or self._active_safety_sources():
            return {"ok": False, "status": "blocked", "message": "Control changed during admission."}
        if hold := admission_hold(self, graph_id, live=mode == Mode.LIVE):
            return hold
        if mode == Mode.REPLAY:
            self._run_task = asyncio.create_task(self._run_replay())
        else:
            self._run_task = asyncio.create_task(self._run_live_or_test())
        return {
            "ok": True,
            "message": f"Run started in mode={mode.value}",
            "run_id": self._state.run_id,
            "graph_id": self._active_graph_id,
            "graph_config_path": str(self._active_graph_config_path or ""),
            "graph_hash": graph_hash,
            "graph_version": graph_version,
            "graph_version_id": graph_version_id,
            "graph_version_path": graph_version_path,
            "startup_vllm": {"enabled": False, "manual_loading_required": True},
        }

    async def pause(self) -> dict[str, Any]:
        """Pause the active run loop."""
        self._state.is_paused = True
        if getattr(self, "_armed_print", None):
            from app.device_recovery import withdraw
            withdraw(self)
        await self._emit_control_event("run_pause", "Run paused by operator", {"status": "paused", "control": "pause", "operator_action": True})
        return {"ok": True, "message": "Paused", "state": self._state.model_dump(mode="json")}

    async def resume(self) -> dict[str, Any]:
        """Resume only an existing task or a scope-verified recovery boundary."""
        # The hot loader stages this method alone, without decorators or new globals.
        if getattr(self, "_admitting_execution", False) or self._error_resume_lock.locked():
            return {"ok": False, "status": "busy", "failure_code": "EXECUTION_ADMISSION_BUSY",
                    "run_id": self._state.run_id, "message": "Execution admission already in progress."}
        self._admitting_execution = True
        try:
            from app.resume_routing import dispatch
            routed = await dispatch(self)
            if routed is not None:
                return routed
            if self._state.stage == Stage.ERROR:
                async with self._error_resume_lock:
                    if self._planning_handoff_active():
                        return {"ok": True, "status": "already_resuming", "run_id": self._state.run_id}
                    if any(getattr(self._state, k) for k in ("stop_requested", "safe_stop_requested", "emergency_stop_requested")) or self._active_safety_sources():
                        return {"ok": False, "status": "blocked", "message": "Use the existing safety recovery controls first."}
                    rejection = await self._plc_service_start_rejection()
                    if rejection:
                        return rejection
                    from app.run_recovery import prepare_error_resume
                    try:
                        execution_id = prepare_error_resume(self)
                    except (ValueError, OSError, KeyError) as exc:
                        return {"ok": False, "status": "blocked", "message": str(exc)}
                    self._state.run_metadata["equipment_terminal_review_retry"] = execution_id
                    self._state.retry_counters.pop("equipment", None)
                    self._state.is_paused = False
                    context = self._state.run_metadata.get(PLANNING_RESUME_CONTEXT_KEY) or {}
                    cycle = int(context.get("cycle_index") or self._state.loop_count + 1)
                    async def continue_error_run():
                        try:
                            return await self._run_planning_cycle_series(
                                first_spec=self._state.current_experiment_spec,
                                design_constraints=context.get("design_constraints") or {},
                                start_cycle=cycle, resume_tail_stage=Stage.EQUIPMENT)
                        finally:
                            self._state.run_metadata.pop("equipment_terminal_review_retry", None)
                    self._set_planning_handoff_task(asyncio.create_task(continue_error_run()))
                    await self._emit_control_event("run_resume", "Operator resumed completed Equipment terminal review; no Skill replay",
                        {"status": "resuming", "workflow_execution_id": execution_id, "recovery_scope": "terminal_review_only"})
                    return {"ok": True, "status": "resuming", "run_id": self._state.run_id}
            self._state.is_paused = False
            await self._emit_control_event("run_resume", "Run resumed by operator", {"status": "resumed", "control": "resume", "operator_action": True})
            return {"ok": True, "message": "Resumed", "state": self._state.model_dump(mode="json")}
        finally:
            self._admitting_execution = False
