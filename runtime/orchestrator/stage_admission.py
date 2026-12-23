"""Bind approval and preparation evidence before stage entry."""

from __future__ import annotations

from copy import deepcopy
from typing import Any
from agents.base_agent import AgentResult
from orchestrator.orchestrator_checkpoint import handoff_checkpoint
from orchestrator.state import AgentRuntimeStatus, Mode, Stage
from orchestrator.supervisor import build_orchestrator_control_plane_snapshot
from policies.guardian_condition import belongs_to_run
from policies.guardian_gate import gate_blocks_execution, guardian_gate
from orchestrator.module_tools import _stop_requested
from orchestrator.module_steps import require_step_success
from policies.validation_policy import validate_bound_output
from orchestrator.runtime_payload import compact_runtime_payload


class StageAdmission:
    def _approval_gate_key(self, stage: Stage, module_runtime: dict[str, Any]) -> str:
        """Return the per-run-loop approval key for one module stage."""
        module_id = str(module_runtime.get("module_id") or stage.value)
        return f"{stage.value}:loop-{self._state.loop_count}:{module_id}"

    def _module_retry_policy(self, module_runtime: dict[str, Any]) -> dict[str, float | int]:
        """Resolve stage retry policy from module config with global fallback."""
        retry = module_runtime.get("retry") if isinstance(module_runtime.get("retry"), dict) else {}
        max_attempts = self._max_retry_per_stage
        raw_max_attempts = retry.get("max_attempts") if isinstance(retry, dict) else None
        if isinstance(raw_max_attempts, int) and raw_max_attempts >= 0:
            max_attempts = raw_max_attempts
        backoff_s = 0.0
        raw_backoff = retry.get("backoff_s") if isinstance(retry, dict) else None
        if isinstance(raw_backoff, (int, float)) and float(raw_backoff) > 0:
            backoff_s = float(raw_backoff)
        return {"max_attempts": int(max_attempts), "backoff_s": backoff_s}

    def _automatic_stage_retry_allowed(self, stage: Stage) -> bool:
        """Prevent a generic stage retry from repeating a physical actuation."""
        if stage not in {Stage.SPECIMEN, Stage.MANIPULATION, Stage.EQUIPMENT}:
            return True
        if self._state.mode == Mode.LIVE:
            return False
        spec = (
            self._state.current_experiment_spec
            if isinstance(self._state.current_experiment_spec, dict)
            else {}
        )
        paths = {
            str(spec.get(key) or "").strip().lower()
            for key in (
                "printer_test_path",
                "test_printer_path",
                "printer_bridge_mode",
                "printer_test_mode",
            )
        }
        paths.discard("")
        physical_paths = {
            "installed_printer",
            "physical_print",
            "actual_print",
            "test_printer_physical_print",
            "bambulab_x2d",
            "live",
        }
        transport = str(spec.get("test_printer_transport") or "").strip().lower()
        return not (transport == "real" and bool(paths & physical_paths))

    def approval_binding(self, stage: Stage) -> dict[str, Any]:
        from orchestrator.approval_binding import module_binding
        from utils.vision_cycle_runtime import current_request
        binding = module_binding(self._state, stage, self._graph_config, self._graph_config_digest(),
                                 self._module_configs, self._owner_module_configs)
        request = current_request(self._state) if stage == Stage.DESIGN else None
        if request:
            binding["vision_preparation"] = dict(request)
            from workspaces.design.profile_reference import publication_pin
            selected = publication_pin(self._state.run_metadata.get("orchestrator_design_contract") or {})
            if selected:
                binding["planning_design"] = selected
        return binding

    def vision_preparation_is_current(self, request):
        from utils.vision_cycle_runtime import plan_cycle_vision_runtime, VisionPreparationHold
        try:
            return plan_cycle_vision_runtime(self._state, self._ctx, request["cycle"]) == request
        except (VisionPreparationHold, KeyError, TypeError, ValueError):
            return False

    async def _hold_vision_preparation(self, request, cycle, status, reason):
        from utils.vision_cycle_runtime import RECEIPT
        self._state.run_metadata[RECEIPT] = {"request": request, "cycle": cycle, "status": "held", "reason": reason}
        self._state.is_paused = True
        status.state, status.success, status.last_result = "blocked", False, reason
        await self._emit(event_type="vision_preparation.held", message=reason,
                         payload={"stage": Stage.DESIGN.value, "cycle": cycle}, level="WARNING")

    def _vision_preparation_approval(self):
        state = self._state
        if (state.stage != Stage.DESIGN or state.is_paused or state.stop_requested or state.safe_stop_requested
                or state.emergency_stop_requested or state.run_metadata.get("active_safety_sources")):
            return None
        if self._is_current_state and not self._is_current_state(state):
            return None
        pre_gate = guardian_gate(state=state, stage=Stage.DESIGN.value, phase="pre",
                                 agent=self._agent_name_for_stage(Stage.DESIGN),
                                 payload={"module_runtime": self._module_runtime_payload(Stage.DESIGN)})
        if pre_gate.get("decision") not in {"allow", "allow_with_warning"}:
            return None
        binding = self.approval_binding(Stage.DESIGN)
        request = binding.get("vision_preparation")
        if not request or not self.vision_preparation_is_current(request):
            return None
        approvals = state.run_metadata.get("runtime_approvals") or {}
        matches = [gate.get("approval_id") for gate in approvals.values() if isinstance(gate, dict)
                   and gate.get("source") == "module_gate" and gate.get("status") == "approved"
                   and gate.get("binding") == binding]
        return matches[0] if len(matches) == 1 else None

    def remember_approval_route(self, binding):
        metadata = self._state.run_metadata
        if (metadata.get("module_approval_route") or {}).get("graph_digest") != binding["graph_digest"]:
            graph = self._graph_config
            metadata["module_approval_route"] = {
                "graph_digest": binding["graph_digest"], "entry": graph.entry_node,
                "finish": list(graph.finish_nodes),
                "edges": [[edge.source, edge.target, edge.condition] for edge in graph.edges],
            }

    async def _module_approval_ready(
        self,
        *,
        stage: Stage,
        agent_name: str,
        module_runtime: dict[str, Any],
        status: AgentRuntimeStatus,
        consume_generated: bool = False,
    ) -> bool:
        """Enforce module.safety.requires_human_approval before executing a stage."""
        safety = module_runtime.get("safety") if isinstance(module_runtime.get("safety"), dict) else {}
        approvals = self._state.run_metadata.setdefault("runtime_approvals", {})
        if not isinstance(approvals, dict):
            approvals = {}
            self._state.run_metadata["runtime_approvals"] = approvals
        gate_key = self._approval_gate_key(stage, module_runtime)
        # The display key contains a loop number but not the run identity.
        def same_run(record):
            return (belongs_to_run(self._state, record)
                    and belongs_to_run(self._state, record.get("binding") or {}))

        gate = approvals.get(gate_key)
        if not same_run(gate):
            gate = None
        if gate is None:
            # A module rename or relaxed safety setting must still invalidate its earlier approval.
            for previous_key, previous in approvals.items():
                previous_binding = previous.get("binding", {}) if isinstance(previous, dict) else {}
                if (same_run(previous) and previous.get("source") == "module_gate"
                        and (previous_binding.get("stage"), previous_binding.get("loop")) == (stage.value, self._state.loop_count)):
                    gate_key, gate = previous_key, previous
                    break
        from utils.vision_cycle_runtime import APPROVAL_REASON, current_request
        vision_request = current_request(self._state) if stage == Stage.DESIGN else None
        if not gate and not safety.get("requires_human_approval") and not vision_request:
            return True
        binding = self.approval_binding(stage)
        generated = "generated_adapter" in binding
        if generated and gate and gate.get("status") in {"pending", "approved"}:
            from orchestrator.approval_binding import generated_target_matches
            if (not self._generated_execution_id or not generated_target_matches(gate, binding) or gate.get("consumed")
                    or gate.get("execution_id") != self._generated_execution_id
                    or gate.get("status") == "approved" and gate.get("decision") != "approved"):
                gate = None
        if gate and gate.get("status") in {"approved", "pending"} and gate.get("binding") != binding:
            # Replace the approval ID as well as the snapshot so stale tabs cannot consent.
            gate = None
        if gate and str(gate.get("status") or "") == "approved":
            if generated and consume_generated:
                gate["consumed"] = True
                self._generated_execution_id = None
            return True
        if gate and str(gate.get("status") or "") in {"rejected", "cancelled"}:
            status.state = "error"
            status.success = False
            self._state.stage = Stage.ERROR
            await self._emit(
                event_type="fatal_error",
                message=f"Human approval {gate.get('status')} for stage={stage.value}",
                payload={
                    "agent": agent_name,
                    "node_id": stage.value,
                    "module_id": module_runtime.get("module_id", ""),
                    "status": "error",
                    "approval_id": gate.get("approval_id", ""),
                    "gate_key": gate_key,
                    "decision": gate.get("status"),
                },
                level="ERROR",
            )
            return False

        if not gate:
            from orchestrator.approval_binding import pending_module_gate
            self.remember_approval_route(binding)
            reason = APPROVAL_REASON if vision_request else "module.safety.requires_human_approval is enabled"
            gate = pending_module_gate(binding, gate_key=gate_key, stage=stage.value,
                                       module_id=module_runtime.get("module_id", stage.value),
                                       agent=agent_name, safety=deepcopy(safety),
                                       title=f"Human approval required: {stage.value}",
                                       reason=reason,
                                       safety_class="module_safety_gate")
            if generated:
                from uuid import uuid4
                self._generated_execution_id = uuid4().hex
                gate["execution_id"] = self._generated_execution_id
            approval_id = gate["approval_id"]
            approvals[gate_key] = gate
            self._state.is_paused = True
            status.state = "waiting_approval"
            status.success = None
            await self._emit(
                event_type="approval.requested",
                message=f"Human approval required before {stage.value}",
                payload={
                    "approval_id": approval_id,
                    "gate_key": gate_key,
                    "title": f"Human approval required: {stage.value}",
                    "reason": reason,
                    "stage": stage.value,
                    "node_id": binding.get("generated_adapter", {}).get("node_id", stage.value),
                    "module_id": module_runtime.get("module_id", ""),
                    "agent": agent_name,
                    "safety_class": "module_safety_gate",
                    "requires_human_approval": True,
                    "status": "waiting_approval",
                    "module_runtime": module_runtime,
                },
                level="WARNING",
            )
        else:
            self._state.is_paused = True
            status.state = "waiting_approval"

        self._state.run_metadata["approval_blocked_stage"] = {
            "stage": stage.value,
            "agent": agent_name,
            "gate_key": gate_key,
            "approval_id": gate.get("approval_id", ""),
        }
        return False

    def _pre_execution_enabled(self, stage: Stage, module_runtime: dict[str, Any]) -> bool:
        """Resolve whether module pre-execution steps should run for this stage."""
        steps = module_runtime.get("pre_execution")
        if not isinstance(steps, list) or not steps:
            return False
        if self._run_orchestrator_before_design is False and stage == Stage.DESIGN:
            return False
        if self._run_orchestrator_before_design is True and stage == Stage.DESIGN:
            return True
        return True

    async def _execute_module_pre_steps(
        self,
        *,
        stage: Stage,
        module_runtime: dict[str, Any],
    ) -> bool:
        """Execute config-declared pre-stage agent steps before the stage handler."""
        if not self._pre_execution_enabled(stage, module_runtime):
            return True
        steps = [step for step in module_runtime.get("pre_execution", []) if isinstance(step, dict) and step.get("enabled", True)]
        for step in steps:
            handler = str(step.get("handler") or "").strip()
            if not handler.startswith("agent."):
                raise RuntimeError(f"Invalid pre_execution handler for stage={stage.value}: {handler}")
            agent_name = handler.removeprefix("agent.")
            if agent_name not in self._agent_registry.names():
                raise RuntimeError(f"Missing pre_execution agent={agent_name} for stage={stage.value}")
            await self._emit(
                event_type="module_pre_step_started",
                message=f"{agent_name}: pre-execution step {step.get('id')} started",
                payload={
                    "agent": agent_name,
                    "node_id": stage.value,
                    "module_id": module_runtime.get("module_id", ""),
                    "status": "running",
                    "module_runtime": module_runtime,
                    "module_pre_step": step,
                },
            )
            try:
                if self._state.is_paused or _stop_requested(self._state):
                    return False
                if agent_name == self._orchestrator_agent_name:
                    key = self._state.run_metadata.get("orchestrator_stage_entry_key")
                    if not key:
                        if not await self._review_stage_entry(stage):
                            return False
                        key = self._state.run_metadata.get("orchestrator_stage_entry_key")
                    data = handoff_checkpoint(self._state.run_metadata, key, action="read").get("payload", {}).get("agent_data", {})
                    result = AgentResult(success=True, summary="Existing handoff admitted this task", data=data)
                else:
                    result = await self._agent_registry.get(agent_name).run(
                        self._state, self._context_for_owner(agent_name, stage)
                    )
                    if self._state.is_paused or _stop_requested(self._state):
                        return False
                    require_step_success(result)
                    ok, reason = validate_bound_output(self._agent_registry, agent_name, result.data)
                    if not ok:
                        raise ValueError(reason)
            except Exception as exc:
                await self._emit(
                    event_type="module_pre_step_failed",
                    message=f"{agent_name}: pre-execution step {step.get('id')} failed",
                    payload={
                        "agent": agent_name,
                        "node_id": stage.value,
                        "module_id": module_runtime.get("module_id", ""),
                        "status": "error",
                        "module_runtime": module_runtime,
                        "module_pre_step": step,
                        "error": str(exc),
                    },
                    level="ERROR",
                )
                raise
            output_key = str(step.get("output_key") or step.get("id") or "pre_execution")
            self._state.run_metadata[output_key] = result.data
            if isinstance(result.data, dict):
                followup = result.data.get("orchestrator_followup")
                if isinstance(followup, dict):
                    self._append_metadata_record("orchestrator_followups", followup)
                    self._state.run_metadata["latest_orchestrator_followup"] = followup
                decisions = result.data.get("decisions")
                if isinstance(decisions, list):
                    for decision in decisions:
                        if isinstance(decision, dict) and decision.get("schema") == "decision_register.v1":
                            self._append_metadata_record("orchestrator_decision_register", decision)
                            self._state.run_metadata["latest_orchestrator_decision"] = decision
                mission_contract = result.data.get("mission_contract")
                if isinstance(mission_contract, dict):
                    self._state.run_metadata["mission_contract"] = mission_contract
                    self._state.run_metadata["latest_mission_contract"] = mission_contract
                orchestration_plan = result.data.get("orchestration_plan")
                if isinstance(orchestration_plan, dict):
                    self._append_metadata_record("orchestration_plans", orchestration_plan, limit=20)
                    self._state.run_metadata["latest_orchestration_plan"] = orchestration_plan
                    await self._record_orchestrator_parallel_checks(plan=orchestration_plan, stage=stage)
                control_plane = result.data.get("orchestrator_control_plane")
                if isinstance(control_plane, dict):
                    self._state.run_metadata["latest_orchestrator_control_plane"] = compact_runtime_payload(control_plane)
                elif isinstance(mission_contract, dict) and isinstance(orchestration_plan, dict):
                    self._state.run_metadata["latest_orchestrator_control_plane"] = compact_runtime_payload(
                        build_orchestrator_control_plane_snapshot(
                            state=self._state,
                            mission_contract=mission_contract,
                            orchestration_plan=orchestration_plan,
                            next_action=str(result.data.get("plan_text") or ""),
                        )
                    )
            completed_payload = {
                "agent": agent_name,
                "node_id": stage.value,
                "module_id": module_runtime.get("module_id", ""),
                "status": "done",
                "module_runtime": module_runtime,
                "module_pre_step": step,
                "result": result.data,
                **result.data,
            }
            pre_step_gate = guardian_gate(
                state=self._state,
                stage=stage.value,
                phase="action",
                payload=completed_payload,
                agent=agent_name,
                tool=handler,
                action=str(step.get("id") or "pre_execution"),
            )
            completed_payload["guardian_gate"] = pre_step_gate
            completed_payload["guardian_contract"] = pre_step_gate.get("guardian_contract", {})
            await self._record_guardian_gate_result(pre_step_gate)
            if gate_blocks_execution(pre_step_gate):
                raise RuntimeError(str(pre_step_gate.get("reason_code") or "guardian_pre_step_gate_blocked"))
            if self._state.is_paused:
                return False
            await self._emit(
                event_type="module_pre_step_completed",
                message=f"{agent_name}: pre-execution step {step.get('id')} completed",
                payload=completed_payload,
            )
            if isinstance(result.data, dict) and isinstance(result.data.get("orchestrator_followup"), dict):
                await self._emit(
                    event_type="orchestrator.followup",
                    message=f"Orchestrator pre-stage follow-up for {stage.value}",
                    payload={
                        "agent": "orchestrator",
                        "node_id": stage.value,
                        "module_id": "orchestrator",
                        "status": result.data["orchestrator_followup"].get("status", "ok"),
                        "orchestrator_followup": result.data["orchestrator_followup"],
                    },
                )
            event_type = str(step.get("event_type") or "").strip()
            if event_type and event_type != "module_pre_step_completed":
                await self._emit(
                    event_type=event_type,
                    message=result.summary,
                    payload={**completed_payload, "node_id": str(step.get("id") or stage.value)},
                )
        return True
