"""
File purpose:
- Execute AX4LAB's closed-loop workflow through a config-driven LangGraph runtime.

Key classes/functions:
- LangGraphRunLoop

Inputs/outputs:
- Input: OrchestratorState, agent registry, graph config, runtime context
- Output: updated OrchestratorState and standard runtime events

Dependencies:
- graphs.compiler.ATRLangGraphCompiler
- graphs.registry.HandlerRegistry
- agents.registry.AgentRegistry

Modification guide:
- Safe places to edit: event metadata, additive state merge fields, new node handlers
- Risky places to edit: stage transition semantics and live-device safety gates
- Related files: graphs/configs/*.yaml, app/controller.py
"""

from __future__ import annotations

from utils.agent_artifact_archive import archive_runtime_stage
import asyncio
import hashlib
import json
from uuid import uuid4
from copy import deepcopy
from pathlib import Path
from typing import Any, Awaitable, Callable, Mapping
from agents.base_agent import AgentContext
from agents.registry import AgentRegistry
from agents.core.orchestrator.capabilities import OwnerCatalog
from orchestrator.handoff_boundary import (
    review_handoff,
    waiting_review,
    authorization_scope,
    incoming_authorization_matches,
)
from orchestrator.orchestrator_checkpoint import handoff_checkpoint
from orchestrator.cycle_progress import after_guardian, record_guardian_completion
from graphs import ATRLangGraphCompiler, HandlerRegistry
from graphs.generated_adapter import GENERATED_MODULE_HANDLER_ID, generated_adapter_enabled
from graphs.review_catalog import installed_module, module_snapshot
from logging_system.error_logger import log_error
from logging_system.event_logger import log_agent_event
from logging_system.structured_logger import StructuredLogger
from orchestrator.state import Mode, OrchestratorState, Stage
from policies.recovery_policy import recovery_action
from policies.guardian_gate import gate_blocks_execution, guardian_gate
from orchestrator.module_tools import ModuleToolRegistryProxy, _stop_requested
from policies.guardian_condition import guardian_review_hold
from policies.retry_policy import bump_retry, should_retry
from policies.safe_stop_policy import safe_stop_reason
from policies.validation_policy import validate_bound_output
from utils.manipulation_execution import sync_manipulation_execution_status
from utils.specimen_execution import sync_specimen_execution_status
from orchestrator.runtime_payload import EventCallback, compact_runtime_payload, trim_runtime_memory
from orchestrator.module_context import GeneratedModuleRuntimeAdapter, ModuleRuntimeContext
from orchestrator.stage_bindings import StageBindings
from orchestrator.stage_events import StageEvents
from orchestrator.stage_results import StageResults
from orchestrator.gate_records import GateRecords
from orchestrator.stage_artifacts import StageArtifacts
from orchestrator.module_steps import ModuleSteps
from orchestrator.stage_admission import StageAdmission


class LangGraphRunLoop(
    StageBindings,
    StageEvents,
    StageResults,
    GateRecords,
    StageArtifacts,
    ModuleSteps,
    StageAdmission,
):
    """Main orchestration engine backed by a compiled LangGraph graph."""

    def __init__(
        self,
        *,
        state: OrchestratorState,
        agent_registry: AgentRegistry,
        orchestrator_agent_name: str,
        ctx: AgentContext,
        logger: StructuredLogger,
        max_retry_per_stage: int = 2,
        interval_seconds: float = 1.25,
        on_event: EventCallback | None = None,
        event_state_required: Callable[[], bool] | None = None,
        graph_config_path: str | Path | None = None,
        module_root: str | Path | None = None,
        run_orchestrator_before_design: bool | None = None,
        owner_catalog: OwnerCatalog | None = None,
        is_current_state: Callable[[OrchestratorState], bool] | None = None,
        planning_publication=None,
        decision_settings: dict | None = None,
        module_configs: Mapping[str, Mapping[str, Any]] | None = None,
        graph_review: Mapping[str, str] | None = None,
    ) -> None:
        self._state = state
        self._agent_registry = agent_registry
        self._orchestrator_agent_name = orchestrator_agent_name
        self._ctx = ctx
        self._logger = logger
        self._max_retry_per_stage = max_retry_per_stage
        self._interval_seconds = interval_seconds
        self._on_event = on_event
        self._announced_wait = None
        self._event_state_required = event_state_required
        self._is_current_state = is_current_state
        self._planning_publication = planning_publication
        self._run_orchestrator_before_design = run_orchestrator_before_design
        self._module_root = self._resolve_module_root(module_root)
        # The controller admits graph, owners and module settings together. A
        # subsequent file edit belongs to the next run, including on tail entry.
        self._graph_config = (deepcopy(owner_catalog.graph_config)
                              if owner_catalog is not None and module_configs is not None
                              else self._load_config(graph_config_path))
        if module_configs is None:
            pinned_modules = module_snapshot(self._module_root / "modules", self._graph_config)
        else:
            pinned_modules = {
                str(module_id): deepcopy(dict(module))
                for module_id, module in module_configs.items()
                if isinstance(module, Mapping)
            }
        from orchestrator.approval_binding import fingerprint
        self._graph_review = dict(graph_review or {})
        self._program_hash = fingerprint([self._graph_config.model_dump(mode="json"), pinned_modules])
        self._module_configs = self._load_module_configs(pinned_modules)
        self._owner_module_configs = self._load_owner_module_configs(pinned_modules)
        self._owner_catalog = owner_catalog or OwnerCatalog(
            agent_registry, self._graph_config, graph_root=self._module_root
        ).snapshot(module_configs=pinned_modules)
        self._orchestrator_settings = {}
        self._supervision_declared = any(binding["owner"] == orchestrator_agent_name and binding.get("executable")
            for binding in self._owner_catalog.describe(state, ctx))
        orchestrator_module = self._owner_module_configs.get(orchestrator_agent_name, {})
        if isinstance(orchestrator_module, dict):
            self._orchestrator_settings = deepcopy(orchestrator_module.get("decision_settings", {}))
        if decision_settings is not None:
            self._orchestrator_settings = deepcopy(decision_settings)
        self._pause_notice_emitted = False
        self._generated_execution_id: str | None = None
        self._pre_run_gate: dict[str, Any] | None = None
        self._handler_registry = self._build_handler_registry()
        self._compiled_graph = ATRLangGraphCompiler(
            self._graph_config, self._handler_registry, modules=pinned_modules, modules_root=self._module_root / "modules"
        ).compile()

    def _graph_config_digest(self) -> str:
        """Return a stable digest for the active runtime graph config."""
        from orchestrator.approval_binding import graph_config_digest
        return graph_config_digest(self._graph_config)

    def _pre_run_gate_payload(self) -> dict[str, Any]:
        """Build the graph-wide Guardian pre-run contract payload."""
        metadata = self._graph_config.metadata if isinstance(self._graph_config.metadata, dict) else {}
        safety = metadata.get("safety") if isinstance(metadata.get("safety"), dict) else {}
        mode_support = [str(item) for item in metadata.get("mode_support", [])] if isinstance(metadata.get("mode_support"), list) else []
        runtime_graph = self._state.run_metadata.get("runtime_graph") if isinstance(self._state.run_metadata.get("runtime_graph"), dict) else {}
        module_versions = []
        for stage, module in sorted(self._module_configs.items()):
            if not isinstance(module, dict):
                continue
            module_versions.append(
                {
                    "stage": stage,
                    "module_id": str(module.get("id") or stage),
                    "handler": str(module.get("handler") or ""),
                    "version": str(module.get("version") or module.get("module_version") or ""),
                    "tools": module.get("tools", []) if isinstance(module.get("tools"), list) else [],
                }
            )
        payload: dict[str, Any] = {
            "schema_version": "guardian_pre_run.v1",
            "status": "ok",
            "graph": {
                "graph_id": self._graph_config.id,
                "graph_name": self._graph_config.name,
                "graph_version": self._graph_config.version,
                "graph_hash": runtime_graph.get("graph_hash") or self._graph_config_digest(),
                "runtime_graph": runtime_graph,
            },
            "mode": self._state.mode.value,
            "mode_support": mode_support,
            "safety_policy": safety,
            "module_versions": module_versions,
            "device_heartbeat": dict(self._state.device_health or {}),
            # Consent records carry historical alarms and module declarations.
            # Their status is evidence, not another recursive source of alarms.
            "operator_approval_status": {
                key: item.get("status") for key, item in (self._state.run_metadata.get("runtime_approvals") or {}).items()
                if isinstance(item, dict)
            },
            "required_user_inputs_present": bool(self._state.current_experiment_spec or self._state.current_experiment_objective),
            "risk_budget": self._state.run_metadata.get("safety_budget") or self._state.run_metadata.get("risk_budget") or {},
        }
        warnings: list[dict[str, str]] = []
        blockers: list[str] = []
        if mode_support and self._state.mode.value not in mode_support:
            payload["failure_code"] = "CONTRACT_SCHEMA_INVALID"
            blockers.append(f"mode={self._state.mode.value} is not supported by graph metadata")
        if self._state.mode == Mode.LIVE and bool(safety.get("live_device_dry_run_required_before_execution")):
            from policies.graph_review import NOTICE, UNVERIFIED
            if self._graph_review:
                payload["graph"]["review"] = dict(self._graph_review)
            else:
                warnings.append({"reason_code": UNVERIFIED, "message": NOTICE})
        if blockers:
            payload["status"] = "blocked"
            payload["blocking_reasons"] = blockers
        if warnings:
            payload["warnings"] = warnings
        return payload

    async def _emit_pre_run_guardian_gate(self) -> dict[str, Any]:
        """Record the graph-wide Guardian pre-run gate before executing any stage."""
        gate = guardian_gate(
            state=self._state,
            stage="runtime",
            phase="pre_run",
            payload=self._pre_run_gate_payload(),
            agent="guardian_agent",
            action="pre_run",
        )
        gate["audit_log"]["graph_program_hash"] = self._program_hash
        if self._graph_review:
            gate["audit_log"]["graph_review"] = dict(self._graph_review)
        await self._record_guardian_gate_result(gate)
        return gate

    def _build_handler_registry(self) -> HandlerRegistry:
        """Register only allowlisted runtime/agent handlers."""
        registry = HandlerRegistry()
        registry.register("runtime.dispatch", self._dispatch_node)
        registry.register("runtime.idle", self._idle_node)
        registry.register("runtime.terminal", self._terminal_node)
        registry.register("runtime.step_complete", self._step_complete_node)
        registry.register(GENERATED_MODULE_HANDLER_ID, self._generated_node)
        for node in self._graph_config.nodes:
            if not node.handler.startswith("agent.") or not node.stage:
                continue
            stage = Stage(node.stage)
            registry.register(node.handler, self._make_agent_node(stage))
        return registry

    async def _dispatch_node(self, runtime_state: dict[str, Any]) -> dict[str, Any]:
        """LangGraph dispatch node; routing is handled by conditional edges."""
        self._state = runtime_state["state"]
        return {"state": self._state}

    async def _idle_node(self, runtime_state: dict[str, Any]) -> dict[str, Any]:
        """Enter the configured first executable stage."""
        self._state = runtime_state["state"]
        next_stage = self._coerce_stage(self._graph_config.next_stage(Stage.IDLE.value, state_metadata=self._state.run_metadata))
        self._state.stage = next_stage
        await self._emit(
            event_type="stage_transition",
            message=f"Transition idle -> {next_stage.value}",
            payload={"node_id": "idle", "status": "done"},
        )
        return {"state": self._state}

    async def _terminal_node(self, runtime_state: dict[str, Any]) -> dict[str, Any]:
        """Terminal stage no-op for complete/error graph states."""
        self._state = runtime_state["state"]
        return {"state": self._state}

    async def _step_complete_node(self, runtime_state: dict[str, Any]) -> dict[str, Any]:
        """Marker node used to finish exactly one runtime step per graph invoke."""
        self._state = runtime_state["state"]
        return {"state": self._state}

    def generated_module_is_current(self, stage: Stage) -> bool:
        """An edited or disabled declaration invalidates the pinned permission."""
        node = self._graph_node_for_stage(stage)
        return bool(node and node.module_id and self._handler_for_stage(stage) == GENERATED_MODULE_HANDLER_ID
                    and installed_module(self._module_root / "modules", node.module_id) == self._module_config_for_stage(stage))

    async def _generated_node(self, runtime_state: dict[str, Any], *, node_id: str = "") -> dict[str, Any]:
        """Route the exact compiled node through ordinary safety and approval gates."""
        self._state = runtime_state["state"]
        stage = self._state.stage
        node = self._graph_node_for_stage(stage)
        if (not node or node.id != node_id or self._graph_config.node_for_stage(stage.value) != node_id
                or not self.generated_module_is_current(stage)):
            self._state.stage = Stage.ERROR
            await self._emit(event_type="routing_error", level="ERROR",
                             message="Generated module binding changed; review and register it again.",
                             payload={"node_id": node_id, "status": "error"})
            return {"state": self._state}
        await self._execute_agent_stage(stage)
        return {"state": self._state}

    def _make_agent_node(self, stage: Stage) -> Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]:
        async def _node(runtime_state: dict[str, Any]) -> dict[str, Any]:
            self._state = runtime_state["state"]
            await self._execute_agent_stage(stage)
            return {"state": self._state}

        return _node

    @staticmethod
    def _coerce_stage(stage_value: str) -> Stage:
        """Convert configured stage strings to typed Stage values."""
        return Stage(stage_value)

    def _observation_task_scope(self) -> dict:
        return {"run_id": self._state.run_id, "loop": self._state.loop_count,
                "specimen_id": (self._state.current_experiment_spec or {}).get("specimen_id", "")}

    def _observation_task_admitted(self) -> bool:
        task = self._state.run_metadata.get("orchestrator_observation_task", {})
        return task.get("scope") == self._observation_task_scope() and task.get("authorization") == authorization_scope(self._state)

    def _hold_observation_refresh(self, key: str) -> None:
        metadata = self._state.run_metadata
        previous = metadata.get("orchestrator_observation_refresh", {})
        if previous.get("status") == "waiting" and previous.get("held_checkpoint") == key:
            return
        metadata["orchestrator_observation_refresh"] = {"status": "waiting", "held_checkpoint": key,
            "scope": self._observation_task_scope(), "action": "refresh_observation",
            "held_stage": self._state.stage.value,
            "kind": "result" if metadata.get("orchestrator_pending_handoff") == key else "entry"}

    def _retire_observation_refresh(self, key: str) -> None:
        held = self._state.run_metadata.get("orchestrator_observation_refresh", {})
        if held.get("status") == "waiting" and held.get("held_checkpoint") == key:
            held["status"] = "retired"
            if self._state.run_metadata.get("orchestrator_waiting_entry") == key:
                self._state.run_metadata.pop("orchestrator_waiting_entry", None)

    async def _review_failure(self, gate, *, retry=False, exc=None):
        """One shared diagnostic path for failed results, gate blocks and exceptions."""
        from agents.core.orchestrator.error_recovery import stopped
        if (self._state.mode.value != 'live' or stopped(self._state)
                or gate.get('decision') not in ('block','error') or not self._supervision_declared):
            return {}
        try:
            owner = self._agent_registry.get(self._orchestrator_agent_name)
            repair = None
            if exc is not None:
                from agents.core.orchestrator.source_check import source_frame
                repair = source_frame(exc)
            item = await owner.review_failure(self._ctx, self._state, gate, retry_allowed=retry, repair=repair,
                                               registry=self._agent_registry)
            if item:
                self._append_guardian_event(item)
                await self._emit(event_type="orchestrator.error_review",
                    message=item.get("diagnosis") or "Failure review unavailable", payload=item, level="WARNING")
            return item
        except Exception as failure:
            self._append_guardian_event(dict(schema='error_review.v1',status='unavailable',
                gate_id=gate.get('gate_id'), error_type=type(failure).__name__))
            return {}

    def _apply_observation_refresh(self, followups: list[dict]) -> bool:
        """Explicit, scoped recapture admission using the existing Vision route."""
        metadata = self._state.run_metadata
        held = metadata.get("orchestrator_observation_refresh", {})
        if held.get("status") != "waiting" or held.get("scope") != self._observation_task_scope():
            return False
        if self._state.stop_requested or self._state.safe_stop_requested or self._state.emergency_stop_requested:
            return False
        observation = metadata.get("orchestrator_observation_task", {})
        pending = metadata.get("orchestrator_pending_handoff")
        if (not observation or self._observation_task_admitted()
                or held.get("held_stage") != self._state.stage.value):
            self._retire_observation_refresh(held["held_checkpoint"])
            return False
        if held.get("kind") == "result":
            record = handoff_checkpoint(metadata, held["held_checkpoint"], action="read")
            active = (pending == held["held_checkpoint"] and record.get("status") in {"prepared", "deferred"}
                      and record.get("payload", {}).get("reuse_observation_task")
                      and record["payload"].get("stage") == self._state.stage.value)
        else:
            active = (not pending and self._state.stage in {Stage.MANIPULATION, Stage.EQUIPMENT}
                      and metadata.get("orchestrator_waiting_entry") == held["held_checkpoint"]
                      and observation.get("checkpoint") == held["held_checkpoint"])
        if not active:
            self._retire_observation_refresh(held["held_checkpoint"])
            return False
        expected = {"action": "refresh_observation", "held_checkpoint": held["held_checkpoint"], **held["scope"]}
        reply = next((record for record in followups if record.get("orchestrator_action") == expected), None)
        if reply is None:
            return False
        if pending:
            if pending != held["held_checkpoint"]:
                return False
            # Retire only routing authorization, preserving the completed owner's
            # result and accounting. This does not execute its physical effect.
            handoff_checkpoint(metadata, pending, action="prepare", payload={"superseded_by_refresh": reply["followup_id"]})
            handoff_checkpoint(metadata, pending, action="consume")
            metadata.pop("orchestrator_pending_handoff", None)
        held.update(status="admitted", followup_id=reply["followup_id"])
        for name in ("orchestrator_observation_task", "orchestrator_incoming_handoff", "orchestrator_waiting_entry"):
            metadata.pop(name, None)
        self._state.stage = Stage.VISION
        return True

    async def _review_stage_entry(self, stage: Stage) -> bool:
        """Review direct entry before owner work; reuse an admitted incoming task.

        Vision, manipulation and post-placement/clearance observation belong to
        the same bounded observation/consumption task. Their owner gates remain
        authoritative, with no new model await inside that fresh-signal chain.
        """
        metadata = self._state.run_metadata
        if not self._supervision_declared:
            return True  # custom graph has not delegated decisions to this owner
        if stage == Stage.GUARDIAN:
            return True  # mandatory safety inspection cannot wait on this model
        if stage in {Stage.VISION, Stage.MANIPULATION, Stage.EQUIPMENT} and self._observation_task_admitted():
            self._retire_observation_refresh(metadata["orchestrator_observation_task"]["checkpoint"])
            return True
        observation = metadata.get("orchestrator_observation_task", {})
        if stage in {Stage.MANIPULATION, Stage.EQUIPMENT} and observation.get("scope") == self._observation_task_scope():
            # Input changed after capture: hold, never insert a model await in
            # the fresh signal chain. Re-enter Vision for a newly admitted task.
            metadata["orchestrator_waiting_entry"] = observation["checkpoint"]
            self._hold_observation_refresh(observation["checkpoint"])
            return False
        incoming = metadata.get("orchestrator_incoming_handoff", {})
        same = ((incoming.get("run_id"), incoming.get("loop"), incoming.get("stage"))
                == (self._state.run_id, self._state.loop_count, stage.value))
        record = handoff_checkpoint(metadata, incoming["key"], action="read") if same else {}
        if stage == Stage.SPECIMEN and record.get("payload", {}).get("supplied_input"):
            matches = getattr(self, "_matches_supplied_input", None)
            admitted = matches and matches(self._state, record)
        else:
            admitted = same and incoming_authorization_matches(self._state, incoming, record)
        if admitted:
            key = incoming["key"]
        else:
            identity = {**self._observation_task_scope(), "stage": stage.value,
                        "authorization": authorization_scope(self._state),
                        "retry": self._state.retry_counters.get(stage.value, 0)}
            key = "entry:" + hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
            record = await review_handoff(state=self._state, ctx=self._context_for_owner(self._orchestrator_agent_name, stage), registry=self._agent_registry,
                catalog=self._owner_catalog, key=key, candidate=stage.value,
                payload={"stage": stage.value, "input": compact_runtime_payload(self._state.current_experiment_spec)},
                settings=self._orchestrator_settings, agent_name=self._orchestrator_agent_name)
            if record.get("status") not in {"prepared", "consumed"}:
                metadata["orchestrator_waiting_entry"] = key
                return False
            handoff_checkpoint(metadata, key, action="consume")
        metadata.pop("orchestrator_waiting_entry", None)
        metadata["orchestrator_stage_entry_key"] = key
        if stage == Stage.VISION:
            metadata["orchestrator_observation_task"] = {"scope": self._observation_task_scope(), "checkpoint": key,
                "authorization": authorization_scope(self._state)}
        return True

    async def _resume_completed_handoff(self, key: str) -> None:
        """Consume only the saved result; never reenter owner/archive/counters."""
        if self._state.is_paused:
            return
        record = handoff_checkpoint(self._state.run_metadata, key, action="read")
        if record.get("status") == "consumed":
            return
        payload = record.get("payload", {})
        stage = Stage(payload["stage"])
        next_stage = Stage(payload["next_stage"])
        if stage == Stage.GUARDIAN and not (
                self._state.stop_requested or self._state.safe_stop_requested or self._state.emergency_stop_requested):
            data = payload.get("result_data")
            data = data if isinstance(data, dict) else {}
            guardian = data.get("guardian")
            decision = guardian.get("decision") if isinstance(guardian, dict) else None
            expected = self._graph_config.next_stage(
                stage.value, guardian_decision=decision, state_metadata={**self._state.run_metadata, "agent_result": data})
            expected = after_guardian(self._state, expected, decision)
            if decision not in ("continue", "stop", "error") or expected != next_stage.value:
                status = self._ensure_agent_status("guardian_agent")
                await self._pause_for_guardian_recovery(
                    stage=stage, status=status, result_data=data,
                    blocked_reason="Saved handoff does not match its Guardian decision; reconciliation is required.")
                return
        if (self._supervision_declared and payload.get("reuse_observation_task")
                and self._state.run_metadata.get("orchestrator_observation_task")
                and not self._observation_task_admitted()):
            self._hold_observation_refresh(key)
            return  # hold stale capture/result; no model await before consumption
        if self._supervision_declared and not payload.get("mandatory") and not (payload.get("reuse_observation_task") and self._observation_task_admitted()):
            project = getattr(self, "_propose_supplied_input", None)
            if (project and stage == Stage.DESIGN and next_stage == Stage.SPECIMEN
                    and not payload.get("authorization_request")):
                if forecast := project(self._state):
                    payload = dict(payload, supplied_input=forecast)
            record = await review_handoff(state=self._state, ctx=self._context_for_owner(self._orchestrator_agent_name, stage), registry=self._agent_registry,
                catalog=self._owner_catalog, key=key, candidate=next_stage.value,
                payload=payload, settings=self._orchestrator_settings, agent_name=self._orchestrator_agent_name)
        if record.get("status") != "prepared":
            return
        if self._state.stop_requested or self._state.safe_stop_requested or self._state.emergency_stop_requested:
            self._state.stage = Stage.COMPLETE
            return
        if self._state.is_paused or not handoff_checkpoint(self._state.run_metadata, key, action="consume")["consume_now"]:
            return
        if agent_name := payload.get("review_waiting_agent"):
            status = self._ensure_agent_status(agent_name)
            status.state, status.success = "idle", True
        self._retire_observation_refresh(key)
        # Commit routing synchronously before event callbacks can fail/cancel.
        self._state.stage = next_stage
        self._state.run_metadata.pop("orchestrator_pending_handoff", None)
        if next_stage in {Stage.COMPLETE, Stage.ERROR}:
            self._state.run_metadata.pop("orchestrator_incoming_handoff", None)
        else:
            self._state.run_metadata["orchestrator_incoming_handoff"] = {
                "key": key, "run_id": self._state.run_id, "loop": self._state.loop_count, "stage": next_stage.value}
        from orchestrator.step_receipt import retain_progress
        retain_progress(self._state, self._run_dir(), "transition")
        await self._record_orchestrator_transition(stage=stage, next_stage=next_stage,
            result_data=payload["result_data"], selected_transition=payload["selected_transition"],
            transition_candidates=payload["transition_candidates"], guardian_context=payload["guardian_context"],
            prepared_decision=record.get("payload", {}).get("decision"))
        await self._record_orchestrator_followup(stage=stage, trigger="post_stage", payload=payload["result_data"],
            next_stage=next_stage, guardian_context=payload["guardian_context"])
        if stage == Stage.GUARDIAN:
            await self._record_orchestrator_loop_reflection(guardian_payload=payload["result_data"].get("guardian", {}), next_stage=next_stage)
        await self._emit(event_type="stage_transition", message=f"Transition {stage.value} -> {next_stage.value}",
            payload={"node_id": stage.value, "status": "done", "from_stage": stage.value, "to_stage": next_stage.value,
                     "transition_candidates": payload["transition_candidates"], "selected_transition": payload["selected_transition"],
                     "orchestrator_checkpoint": key,
                     "orchestrator_decision": self._state.run_metadata.get("latest_orchestrator_decision", {}),
                     "orchestrator_handoff": self._state.run_metadata.get("latest_orchestrator_handoff", {}),
                     "orchestrator_followup": self._state.run_metadata.get("latest_orchestrator_followup", {})})

    @archive_runtime_stage
    async def _execute_agent_stage(self, stage: Stage) -> None:
        """Execute one configured agent stage and update state for the next step."""
        if self._state.stage != stage:
            await self._emit(
                event_type="stage_mismatch",
                message=f"LangGraph routed node={stage.value} while state.stage={self._state.stage.value}",
                payload={"node_id": stage.value, "status": "skipped"},
                level="WARNING",
            )
            return
        followups = await self._drain_operator_followups(stage=stage, phase="pre_stage")
        if self._apply_observation_refresh(followups):
            return  # next tick reviews the NEW enclosing task before capture
        pending = self._state.run_metadata.get("orchestrator_pending_handoff")
        if pending:
            await self._resume_completed_handoff(pending)
            return
        handler = self._handler_for_stage(stage)
        module_runtime = self._module_runtime_payload(stage)
        module_id = str(module_runtime.get("module_id") or stage.value)
        is_generated_adapter = handler == GENERATED_MODULE_HANDLER_ID
        agent_name = self._agent_name_for_stage(stage)
        from orchestrator.step_receipt import invalid_device_binding
        if invalid_device_binding(stage.value, agent_name, module_runtime.get("pre_execution") or [],
                                  self._module_internal_steps(module_runtime)):
            self._state.stage = Stage.ERROR
            await self._emit(event_type="routing_error", level="ERROR",
                             message="Device agents require their own guarded graph stage",
                             payload={"node_id":stage.value, "status":"error", "reason_code":"DEVICE_STAGE_REQUIRED"})
            return
        if not agent_name and not is_generated_adapter:
            self._state.stage = Stage.ERROR
            await self._emit(
                event_type="routing_error",
                message=f"No agent routing for stage={stage.value}",
                payload={"node_id": stage.value, "status": "error", "handler": handler, "module_runtime": module_runtime},
                level="ERROR",
            )
            return

        if is_generated_adapter:
            enabled, errors = generated_adapter_enabled(module_id, {"module": self._module_config_for_stage(stage)}, self._module_root / "modules")
            if not enabled:
                self._state.stage = Stage.ERROR
                await self._emit(
                    event_type="routing_error",
                    message=f"Generated adapter is not executable for stage={stage.value}",
                    payload={
                        "node_id": stage.value,
                        "status": "error",
                        "handler": handler,
                        "agent": f"generated:{module_id}",
                        "errors": errors,
                        "module_runtime": module_runtime,
                    },
                    level="ERROR",
                )
                return
            agent_name = f"generated:{module_id}"
            digest = self._module_config_for_stage(stage)["metadata"]["generated_adapter_sha256"]
            agent = GeneratedModuleRuntimeAdapter(self._module_root / "modules", module_id, digest)
        else:
            if agent_name not in self._agent_registry.names():
                self._state.stage = Stage.ERROR
                await self._emit(
                    event_type="routing_error",
                    message=f"Configured handler resolved to missing agent={agent_name}",
                    payload={
                        "node_id": stage.value,
                        "status": "error",
                        "handler": handler,
                        "agent": agent_name,
                        "module_runtime": module_runtime,
                    },
                    level="ERROR",
                )
                return
            agent = self._agent_registry.get(agent_name)

        status = self._ensure_agent_status(agent_name)
        status.state = "running"
        status.success = None
        status.run_id = self._state.run_id
        status.loop_id = self._state.loop_count
        status.mode = self._state.mode.value

        if module_runtime:
            self._state.run_metadata.setdefault("module_runtime", {})[stage.value] = module_runtime
        from utils.hardware_alert_lifecycle import refresh_before_gate
        for resolution in await refresh_before_gate(self._state, getattr(self._ctx, 'tools', None)):
            await self._emit(event_type='hardware_alert.resolved',
                message='Hardware monitor fault resolved by fresh matching telemetry', payload=resolution)
        pre_gate = guardian_gate(
            state=self._state,
            stage=stage.value,
            phase="pre",
            payload={"module_runtime": module_runtime},
            agent=agent_name,
        )
        await self._record_guardian_gate_result(pre_gate)
        if pre_gate.get("decision") == "require_human_approval":
            status.state = "waiting_approval"
            return
        if stage != Stage.GUARDIAN and gate_blocks_execution(pre_gate):
            await self._review_failure(pre_gate)
            status.state = "blocked"
            status.last_result = str(pre_gate.get("reason_code") or pre_gate.get("decision") or "guardian_gate_blocked")
            status.last_run_time = self._agent_now_iso(agent)
            status.success = False
            target_stage = Stage.COMPLETE if str(pre_gate.get("decision")) == "safe_stop" else Stage.GUARDIAN
            self._state.stage = target_stage
            await self._emit(
                event_type="stage_transition",
                message=f"Guardian pre-gate routed {stage.value} -> {target_stage.value}",
                payload={
                    "agent": "guardian_agent",
                    "node_id": stage.value,
                    "status": "blocked",
                    "from_stage": stage.value,
                    "to_stage": target_stage.value,
                    "guardian_gate": pre_gate,
                },
                level="WARNING",
            )
            await self._record_orchestrator_followup(
                stage=stage,
                trigger="guardian_pre_gate_block",
                payload={"guardian_gate": pre_gate, "status": "blocked"},
                next_stage=target_stage,
                guardian_context=pre_gate,
                level="WARNING",
            )
            return
        from utils.vision_cycle_runtime import (
            current_request, prepare_cycle_vision_runtime, require_unclaimed_local_cycle, VisionPreparationHold,
        )
        request = current_request(self._state) if stage == Stage.DESIGN else None
        if stage == Stage.DESIGN and not request:
            cycle = (self._state.run_metadata.get("orchestrator_design_contract") or {}).get("cycle_index")
            if type(cycle) is int and cycle > 0:
                try:
                    require_unclaimed_local_cycle(self._run_dir(), cycle)
                except VisionPreparationHold as exc:
                    await self._hold_vision_preparation(None, cycle, status, str(exc))
                    return
        if not await self._module_approval_ready(stage=stage, agent_name=agent_name, module_runtime=module_runtime, status=status):
            return
        from policies.guardian_gate_lifecycle import new_agent_attempt
        agent_attempt = new_agent_attempt(self._state, pre_gate["gate_id"], stage=stage.value)
        from experiments.workcell import Busy
        from orchestrator.step_receipt import StepReceipt
        receipt = parallel = None
        try:
            self._apply_fault_injection()
            if not await self._review_stage_entry(stage):
                status.state = "waiting"
                return
            if self._state.is_paused or _stop_requested(self._state):
                status.state = "waiting"
                return
            await self._emit(
                event_type="agent_started",
                message=f"{agent_name}: started",
                payload={"agent": agent_name, "node_id": stage.value, "status": "running", "module_runtime": module_runtime},
            )
            await self._emit_module_graph_started(stage, agent_name, module_runtime)
            if not await self._execute_module_pre_steps(stage=stage, module_runtime=module_runtime):
                status.state = "waiting"
                return
            await self._execute_module_internal_steps(stage=stage, agent_name=agent_name, module_runtime=module_runtime)
            if self._state.is_paused or _stop_requested(self._state):
                status.state = "waiting"
                return
            if request:
                try:
                    await prepare_cycle_vision_runtime(self._state, self._ctx, request["cycle"],
                        run_dir=self._run_dir(), authorize=self._vision_preparation_approval)
                except VisionPreparationHold as exc:
                    await self._hold_vision_preparation(request, request["cycle"], status, str(exc))
                    return
            if is_generated_adapter:
                # Entry review and pre-steps can await user events. Recheck inputs after
                # them and consume once, before any retry or cancellation can replay it.
                if (self._state.stage != stage or not self.generated_module_is_current(stage)
                        or self._is_current_state and not self._is_current_state(self._state)):
                    self._state.stage = Stage.ERROR
                    status.state, status.success = "error", False
                    await self._emit(event_type="routing_error", level="ERROR",
                                     message="Generated module binding changed during admission.",
                                     payload={"node_id": stage.value, "status": "error"})
                    return
                if not await self._module_approval_ready(stage=stage, agent_name=agent_name,
                        module_runtime=module_runtime, status=status, consume_generated=True):
                    return
            ctx = self._context_for_stage(stage)
            if stage == Stage.DESIGN and isinstance(ctx, ModuleRuntimeContext) and ctx.harness_settings.enabled:
                ctx._defer_harness_design_ready = True
            receipt = StepReceipt(self._state, stage.value, getattr(self._ctx, "paths", None), self._run_dir())
            try:
                receipt.start()
                if receipt.ticket and isinstance(ctx, ModuleRuntimeContext):
                    ctx.tools.bind_running_step(receipt.ticket)
                if stage == Stage.EQUIPMENT and (release := getattr(self, "_printer_release", None)):
                    release.measuring(receipt.ticket)
            except Busy as exc:
                from agents.core.orchestrator.error_recovery import workcell_failure
                status.state, status.success, status.last_result = "error", False, str(exc)
                failure = workcell_failure(self._state, agent_name, str(exc))
                if failure:
                    await self._review_failure(failure)
                self._state.stage = Stage.ERROR
                await self._emit(event_type="workcell.held", message=str(exc), level="WARNING",
                    payload={"agent": agent_name, "node_id": stage.value, "status":"blocked", "reason_code":str(exc)})
                return
            binding = getattr(self, "_owner_repair", None)
            self._owner_repair = None
            if (binding and binding[:4] == (self._state.run_id,self._state.loop_count,stage,agent_attempt["work_id"])
                    and self._state.run_metadata.get("latest_error_review") is binding[-1][-1]):
                from agents.core.orchestrator.source_check import run_with_binding
                result = await run_with_binding(agent,self._state,ctx,binding[-1])
            elif (stage == Stage.EQUIPMENT and agent_name == "equipment_agent"
                  and isinstance(ctx, ModuleRuntimeContext) and self._state.mode == Mode.LIVE
                  and self._state.current_experiment_spec.get("qm100t_trial")):
                from orchestrator.qm_parallel import ParallelRemoval
                parallel = ParallelRemoval(self, receipt, pre_gate)
                result = await parallel.run(agent, ctx)
            else:
                result = await agent.run(self._state, ctx)
            if stage == Stage.MANIPULATION and (join := getattr(self, "_qm_join", None)):
                # Keep the placement inputs stable until the reader has its
                # terminal review. Actual retrieval and disposal are complete.
                await join.finished.wait()
            result_data = result.data if isinstance(result.data, dict) else {}
            gate_payload = compact_runtime_payload(result_data)
            if not isinstance(gate_payload, dict):
                gate_payload = {}
            if result.success is False:
                gate_payload.setdefault("failure_code", "AGENT_RESULT_FAILED")
            ok, validation_msg = validate_bound_output(self._agent_registry, agent_name, result_data, stage=stage.value)
            if not ok:
                gate_payload["failure_code"] = "CONTRACT_SCHEMA_INVALID"
                existing_blockers = gate_payload.get("blocking_reasons")
                if isinstance(existing_blockers, list):
                    existing_blockers.append(validation_msg)
                elif existing_blockers:
                    gate_payload["blocking_reasons"] = [str(existing_blockers), validation_msg]
                else:
                    gate_payload["blocking_reasons"] = [validation_msg]
                validation_gate = guardian_gate(
                    state=self._state,
                    stage=stage.value,
                    phase="post",
                    payload=gate_payload,
                    agent=agent_name,
                )
                validation_gate["audit_log"]["agent_attempt"] = dict(agent_attempt)
                result_data["guardian_gate"] = validation_gate
                result_data["guardian_contract"] = validation_gate.get("guardian_contract", {})
                result_data.setdefault("incident_records", []).extend(validation_gate.get("incident_records", []))
                result_data.setdefault("corrective_actions", []).extend(validation_gate.get("corrective_actions", []))
                await self._record_guardian_gate_result(validation_gate)
                raise ValueError(validation_msg)

            post_gate = guardian_gate(
                state=self._state,
                stage=stage.value,
                phase="post",
                payload=gate_payload,
                agent=agent_name,
            )
            post_gate["audit_log"]["agent_attempt"] = dict(agent_attempt)
            result_data["guardian_gate"] = post_gate
            result_data["guardian_contract"] = post_gate.get("guardian_contract", {})
            if post_gate.get("incident_records"):
                result_data.setdefault("incident_records", []).extend(post_gate.get("incident_records", []))
            if post_gate.get("corrective_actions"):
                result_data.setdefault("corrective_actions", []).extend(post_gate.get("corrective_actions", []))
            runtime_artifacts = await self._register_runtime_artifacts_async(stage, agent_name, result_data)
            bound_design = False
            if stage == Stage.DESIGN and getattr(ctx, "_defer_harness_design_ready", False):
                from agents.design.execution import BoundDesignHandoff
                bound_design = isinstance(result_data, BoundDesignHandoff)
            if bound_design:
                self._merge_agent_data(stage, result_data)  # Before exposing a successful status, even to error observers.
            status.state = "idle"
            status.last_result = result.summary
            status.last_run_time = self._agent_now_iso(agent)
            status.success = result.success
            if not bound_design:
                self._merge_agent_data(stage, result_data)
            elif not gate_blocks_execution(post_gate):
                from experiments.lhs_progress import record_design_ready
                await record_design_ready(self._state, ctx, result_data["experiment_spec"])
            if stage == Stage.MANIPULATION and (not result.success or gate_blocks_execution(post_gate)):
                sync_manipulation_execution_status(self._state, stage, failed=True)
                status.state, status.success = "error", False
            if stage == Stage.SPECIMEN and (not result.success or gate_blocks_execution(post_gate)):
                sync_specimen_execution_status(self._state, stage, failed=True)
                status.state, status.success = "error", False
            completion_blocked = result.success is not True or gate_blocks_execution(post_gate)
            if completion_blocked:
                status.state, status.success = "error", False
            completion_pending = status.state in {"running", "waiting"}
            from utils.vision_polling import vision_poll_pending
            if (not completion_blocked and stage == Stage.VISION
                    and (result_data.get("transition_decision") == "vision_utm_monitoring"
                         or vision_poll_pending(self._state)
                         or result_data.get("pending_operator_input") is True)):
                # A successful monitoring tick is not a completed verification.
                status.state, status.success = "waiting", None
                completion_pending = True
            review_wait = not completion_blocked and not completion_pending and (
                post_gate["decision"] == "require_human_approval" or guardian_review_hold(self._state) is not None
            )
            if review_wait:
                # Preserve the result for a checked handoff, but do not attest
                # completion or repeat a physical handler during the hold.
                post_gate["audit_log"]["specimen_id"] = self._state.current_experiment_spec.get("specimen_id", "")
                status.state, status.success, completion_pending = "waiting", None, True
            receipt.end("unknown" if completion_blocked else "waiting" if completion_pending else "completed",
                        result_data)
            if not completion_blocked and not completion_pending:
                from policies.guardian_gate_lifecycle import complete_agent_attempt
                complete_agent_attempt(post_gate, result_data)
                # _merge_agent_data compacted the gate before the receipt closed.
                # Publish only this attempt's new attestation to that same copy.
                completion = post_gate.get("audit_log", {}).get("agent_completion")
                saved = self._state.run_metadata.get(f"{stage.value}_agent_payload") or {}
                recorded = saved.get("guardian_gate") or {}
                audit = recorded.get("audit_log") or {}
                if (completion and recorded.get("gate_id") == post_gate["gate_id"]
                        and audit.get("agent_attempt") == post_gate["audit_log"].get("agent_attempt")):
                    audit["agent_completion"] = deepcopy(completion)
            await self._record_guardian_gate_result(post_gate)
            log_agent_event(
                self._logger,
                run_id=self._state.run_id,
                agent_name=agent_name,
                event_type="blocked" if completion_blocked else "progress" if completion_pending else "completed",
                message=result.summary,
                payload=compact_runtime_payload(result.data),
                experiment_id=self._state.experiment_id,
            )
            await self._emit(
                event_type="agent_result",
                message=f"{agent_name}: {result.summary}",
                payload={"agent": agent_name, "node_id": stage.value, "status": status.state if status.state in {"running", "waiting", "error"} else "done", "module_runtime": module_runtime, "result": compact_runtime_payload(result.data)},
            )
            if not completion_blocked and not completion_pending:
                await self._emit_module_graph_completed(stage, agent_name, module_runtime, compact_runtime_payload(result_data))
            await self._emit_artifact_events(
                stage,
                agent_name,
                result_data,
                registered_artifacts=runtime_artifacts,
            )

            if parallel and parallel.task:
                # The QM return already owns Equipment's outgoing graph edge.
                # Publish the late result, never route the completed motion twice.
                if completion_blocked or completion_pending:
                    parallel.mark["result_review"] = "held"
                    self._state.is_paused = True
                    await self._review_failure(post_gate)
                else:
                    parallel.mark["result_review"] = "complete"
                return

            if await self._pause_for_vision_intervention(
                stage=stage,
                agent_name=agent_name,
                status=status,
                result_data=result_data,
            ):
                return

            if stage != Stage.GUARDIAN and gate_blocks_execution(post_gate):
                from agents.core.orchestrator.error_recovery import retryable, stopped
                budget = self._module_retry_policy(module_runtime)
                def can_retry():
                    return (self._automatic_stage_retry_allowed(stage)
                            and should_retry(self._state, stage.value, int(budget["max_attempts"]))
                            and retryable(self._state, post_gate, result_data))
                item = await self._review_failure(post_gate, retry=can_retry())
                # A missing reviewer does not disable the configured software
                # retry policy. A reviewed reconciliation or superseded run wins.
                automatic = not item or item.get("status") == "unavailable"
                selected = item.get("status") == "reviewed" and item.get("action") == "retry_owner"
                if ((automatic or selected) and self._state.stage == stage and not stopped(self._state)
                        and can_retry() and new_agent_attempt(self._state, "", stage=stage.value)["work_id"]
                        == agent_attempt["work_id"]):
                    count = bump_retry(self._state, stage.value)
                    if selected:
                        item.update(status="retrying", retry_count=count)
                    await self._emit(event_type="retry", message="Retrying failed software operation",
                                     payload={**item, "node_id": stage.value, "retry_count": count,
                                              "retry_source": "policy" if automatic else "orchestrator"},
                                     level="WARNING")
                    if budget["backoff_s"] > 0:
                        await asyncio.sleep(budget["backoff_s"])
                    return
                target_stage = Stage.COMPLETE if str(post_gate.get("decision")) == "safe_stop" else Stage.GUARDIAN
                self._state.stage = target_stage
                await self._emit(
                    event_type="stage_transition",
                    message=f"Guardian post-gate routed {stage.value} -> {target_stage.value}",
                    payload={
                        "agent": "guardian_agent",
                        "node_id": stage.value,
                        "status": "blocked",
                        "from_stage": stage.value,
                        "to_stage": target_stage.value,
                        "guardian_gate": post_gate,
                    },
                    level="WARNING",
                )
                await self._record_orchestrator_followup(
                    stage=stage,
                    trigger="guardian_post_gate_block",
                    payload=compact_runtime_payload(result_data),
                    next_stage=target_stage,
                    guardian_context=post_gate,
                    level="WARNING",
                )
                return

            guardian_decision = "continue"
            if stage == Stage.GUARDIAN:
                if await self._pause_for_guardian_recovery(stage=stage, status=status, result_data=result_data):
                    return
                guardian_decision = result_data["guardian"]["decision"]
                record_guardian_completion(self._state)
            transition_context = {**self._state.run_metadata, "agent_result": compact_runtime_payload(result.data)}
            next_stage = self._coerce_stage(
                self._graph_config.next_stage(
                    stage.value,
                    guardian_decision=guardian_decision,
                    state_metadata=transition_context,
                )
            )
            candidates = self._graph_config.transition_candidates(stage.value)
            if (stage == Stage.GUARDIAN
                    and after_guardian(self._state, next_stage.value, guardian_decision) != next_stage.value):
                # Complete here, before reserving a handoff or asking for the next design.
                # Preserve the actual Guardian decision and the configured edges for audit.
                next_stage = Stage.COMPLETE
                candidates = [{"from_stage": stage.value, "to_stage": next_stage.value,
                               "condition": "cycle_budget", "default": False,
                               "metadata": {"completed_cycles": self._state.loop_count}}, *candidates]
            selected_candidate = next(
                (candidate for candidate in candidates if str(candidate.get("to_stage")) == next_stage.value),
                {},
            )
            key = f"{self._state.run_id}:{stage.value}:{uuid4()}"
            handoff_checkpoint(self._state.run_metadata, key, action="prepare", payload={
                "stage": stage.value, "next_stage": next_stage.value, "result_data": compact_runtime_payload(result_data),
                **({"review_waiting_agent": agent_name} if review_wait else {}),
                "selected_transition": selected_candidate, "transition_candidates": candidates,
                "guardian_context": post_gate, "mandatory": next_stage in {Stage.GUARDIAN, Stage.COMPLETE, Stage.ERROR},
                "reuse_observation_task": stage in {Stage.VISION, Stage.MANIPULATION}
                    and next_stage in {Stage.VISION, Stage.MANIPULATION, Stage.EQUIPMENT}})
            self._state.run_metadata["orchestrator_pending_handoff"] = key
            await self._resume_completed_handoff(key)
        except asyncio.CancelledError:
            if receipt:
                receipt.end()
            raise
        except Exception as exc:
            if receipt:
                receipt.end()
            if parallel and parallel.task:
                # An exception in the result reader must survive the change of
                # stage. A completed measurement or removal must never rerun.
                parallel.mark.update(result_review="held", review_error=type(exc).__name__)
                status.state, status.success, status.last_result = "error", False, str(exc)
                self._state.is_paused = True
                await self._emit(event_type="agent_failed", level="ERROR",
                    message=f"{agent_name}: {exc}", payload={"agent": agent_name,
                        "node_id": stage.value, "status": "error", "error": str(exc),
                        "failure_code": type(exc).__name__, "result_review": "held"})
                return
            # Once a completed result exists, a late review/event failure may not
            # retry a successful physical action or increment Guardian again.
            if self._state.run_metadata.get("orchestrator_pending_handoff") or self._state.stage != stage:
                self._state.run_metadata["orchestrator_handoff_error"] = type(exc).__name__
                return
            if stage == Stage.MANIPULATION:
                sync_manipulation_execution_status(self._state, stage, failed=True)
            if stage == Stage.SPECIMEN:
                sync_specimen_execution_status(self._state, stage, failed=True)
            exception_gate = guardian_gate(
                state=self._state,
                stage=stage.value,
                phase="exception",
                payload={
                    "status": "failed",
                    "failure_code": exc.__class__.__name__,
                    "error": str(exc),
                    "agent_exception": True,
                    "module_runtime": module_runtime,
                },
                agent=agent_name,
            )
            exception_gate["audit_log"]["agent_attempt"] = dict(agent_attempt)
            await self._record_guardian_gate_result(exception_gate)
            status.state = "error"
            status.last_result = str(exc)
            status.last_run_time = self._agent_now_iso(agent)
            status.success = False
            log_error(
                self._logger,
                run_id=self._state.run_id,
                where=f"{agent_name}@{stage.value}",
                error=exc,
                state_snapshot=compact_runtime_payload(self._state.model_dump(mode="json")),
            )
            await self._emit_module_graph_failed(stage, agent_name, module_runtime, exc)

            retry_policy = self._module_retry_policy(module_runtime)
            max_attempts = int(retry_policy["max_attempts"])
            backoff_s = float(retry_policy["backoff_s"])
            from agents.harness.tasks import OwnerEffectNotReplayable
            automatic_retry_allowed = (not isinstance(exc, OwnerEffectNotReplayable)
                                       and self._automatic_stage_retry_allowed(stage))
            review = await self._review_failure(exception_gate, exc=exc)
            from agents.core.orchestrator.error_recovery import stopped
            if (automatic_retry_allowed and should_retry(self._state, stage.value, max_attempts)
                    and not stopped(self._state) and not self._state.is_paused and self._state.stage == stage):
                if review.get("action") == "repair_source" and review.get("status") == "reviewed":
                    from agents.core.orchestrator.source_check import verified_binding, source_frame
                    try:
                        fixed = verified_binding(exc,source_frame(exc),review["patch"],stage.value)
                        if fixed:
                            self._owner_repair = (self._state.run_id,self._state.loop_count,stage,
                                                  agent_attempt["work_id"],(*fixed,review))
                    except (KeyError,ValueError,TypeError,OSError,SyntaxError):
                        review["patch"]["application_status"] = "not_verified"
                retry_count = bump_retry(self._state, stage.value)
                action = recovery_action(stage.value, str(exc))
                await self._emit(
                    event_type="retry",
                    message=f"Retry stage={stage.value} attempt={retry_count}",
                    payload={
                        "agent": agent_name,
                        "node_id": stage.value,
                        "status": "retry",
                        "error": str(exc),
                        "recovery": action,
                        "module_runtime": module_runtime,
                        "retry_policy": {"max_attempts": max_attempts, "backoff_s": backoff_s},
                        "retry_count": retry_count,
                        "automatic_retry_allowed": automatic_retry_allowed,
                        "guardian_gate": exception_gate,
                    },
                    level="WARNING",
                )
                await self._record_orchestrator_followup(
                    stage=stage,
                    trigger="retry",
                    payload={"status": "retry", "error": str(exc), "recovery": action, "guardian_gate": exception_gate},
                    next_stage=stage,
                    guardian_context=exception_gate,
                    level="WARNING",
                )
                if backoff_s > 0:
                    await asyncio.sleep(backoff_s)
            else:
                self._state.stage = Stage.ERROR
                await self._emit(
                    event_type="fatal_error",
                    message=(f"Stage={stage.value} exceeded retry budget: {exc}" if automatic_retry_allowed
                             else f"Stage={stage.value} failed; automatic retry suppressed: {exc}"),
                    payload={
                        "agent": agent_name,
                        "node_id": stage.value,
                        "status": "error",
                        "error": str(exc),
                        "module_runtime": module_runtime,
                        "retry_policy": {"max_attempts": max_attempts, "backoff_s": backoff_s},
                        "automatic_retry_allowed": automatic_retry_allowed,
                        "automatic_retry_suppressed": not automatic_retry_allowed,
                        "guardian_gate": exception_gate,
                    },
                    level="ERROR",
                )
                await self._record_orchestrator_followup(
                    stage=stage,
                    trigger="fatal_error",
                    payload={"status": "error", "error": str(exc), "guardian_gate": exception_gate},
                    next_stage=Stage.ERROR,
                    guardian_context=exception_gate,
                    level="ERROR",
                )

    async def _review_held(self) -> bool:
        notice = waiting_review(self._state)
        if notice and notice != self._announced_wait:
            self._announced_wait = notice
            reason = {
                "failed": "인계 검토에 실패했습니다. 검토 기록을 확인한 뒤 다시 요청하세요.",
                "refresh_observation": "관측 조건이 바뀌었습니다. 새 관측 요청을 기다리고 있습니다.",
            }.get(notice["decision"], "인계 검토가 보류됐습니다. 작업자 답변 또는 담당 모듈의 상태 변경을 기다리고 있습니다.")
            await self._emit(event_type="orchestrator.handoff_waiting", level="WARNING",
                             message=f"{self._state.stage.value} · {reason}",
                             payload={**notice, "status": "waiting", "node_id": self._state.stage.value,
                                      "agent": "orchestrator", "requires_response": True})
        return notice is not None

    async def step(self) -> None:
        """Invoke the compiled LangGraph graph for exactly one runtime step."""
        # Live planning drives a controller-owned loop with step() rather than run().
        # A pending handoff may poll many times; do not re-check or dispatch on pause.
        if self._is_current_state and not self._is_current_state(self._state):
            raise RuntimeError("Execution state was replaced before dispatch")
        if self._planning_publication and self._pre_run_gate is None and not (
            self._state.is_paused or self._state.safe_stop_requested
            or self._state.stop_requested or self._state.emergency_stop_requested
        ):
            self._pre_run_gate = await self._emit_pre_run_guardian_gate()
            if self._is_current_state and not self._is_current_state(self._state):
                raise RuntimeError("Execution state was replaced during preflight")
        if self._pre_run_gate and gate_blocks_execution(self._pre_run_gate):
            self._state.stage = Stage.COMPLETE if self._pre_run_gate.get("decision") == "safe_stop" else Stage.ERROR
            return
        if self._state.safe_stop_requested or self._state.stop_requested or self._state.emergency_stop_requested:
            self._state.stage = Stage.COMPLETE
            await self._emit(
                event_type="safe_stop",
                message=safe_stop_reason("safe_stop_requested flag"),
                payload={"node_id": "guardian", "status": "done"},
            )
            return
        if self._state.is_paused or guardian_review_hold(self._state, self.approval_binding):
            self._state.is_paused = True
            return
        if await self._review_held():
            return
        if self._planning_publication and await self._planning_publication(self):
            return
        from agents.harness.native_runtime import native_scope
        with native_scope(self._state.stage.value):
            result = await self._compiled_graph.ainvoke({"state": self._state})
        if isinstance(result, dict) and isinstance(result.get("state"), OrchestratorState):
            self._state = result["state"]
        if self._planning_publication and self._state.stage == Stage.SPECIMEN:
            await self._planning_publication(self)
        if self._state.stage not in (Stage.COMPLETE, Stage.ERROR) and not self._state.is_paused:
            await self._review_held()

    async def run(self) -> OrchestratorState:
        """Run until complete/error/stop_requested using the compiled LangGraph runtime."""
        pre_run_gate = await self._emit_pre_run_guardian_gate()
        self._pre_run_gate = pre_run_gate
        await self._emit(
            event_type="run_start",
            message="LangGraph orchestration run started",
            payload={"node_id": self._state.stage.value, "status": "running", "guardian_gate": pre_run_gate},
        )
        if gate_blocks_execution(pre_run_gate):
            self._state.stage = Stage.COMPLETE if str(pre_run_gate.get("decision")) == "safe_stop" else Stage.ERROR
        while True:
            if _stop_requested(self._state):
                self._state.stage = Stage.COMPLETE
                await self._emit(event_type="run_stop", message="Stop requested by operator")
                break

            if self._state.stage in {Stage.COMPLETE, Stage.ERROR}:
                break

            if self._state.is_paused:
                if not self._pause_notice_emitted:
                    await self._emit(event_type="paused", message="Run paused")
                    self._pause_notice_emitted = True
                await asyncio.sleep(0.25)
                continue

            self._pause_notice_emitted = False
            await self.step()
            trim_runtime_memory()
            await asyncio.sleep(self._interval_seconds)

        final_event = "run_complete" if self._state.stage == Stage.COMPLETE else "run_error"
        await self._emit(
            event_type=final_event,
            message=f"Run finished in stage={self._state.stage.value}",
            payload={"node_id": self._state.stage.value, "status": self._state.stage.value},
        )
        return self._state
