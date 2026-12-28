"""Drive design publication and the planning cycle series."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from typing import Any
from copy import deepcopy
from agents.design.agent import DesignAgent
from app.live_presentation import pin_presentation
from orchestrator.handoff_boundary import review_handoff, authorization_scope, authorization_matches
from uuid import uuid4
from orchestrator.orchestrator_checkpoint import handoff_checkpoint
from orchestrator.state import Stage
from orchestrator.settings_setup import run_target
from policies.guardian_gate import gate_blocks_execution
from utils.vision_cycle_runtime import VisionPreparationHold
from utils.ids import run_purpose
from utils.vision_operator_intervention import INTERVENTION_SCHEMA
from app.control.contracts import PlanningModuleApprovalPending, _reserve_run_start, step_with_scheduled_retries


class DesignHandoff:
    async def _await_supplied_vision_gate(self, loop) -> None:
        """Keep the already admitted, unprinted part on its original LangGraph step."""
        from app.workcell_review import run_inputs
        from utils.vision_cycle_runtime import current_request

        state = loop._state
        request = current_request(state)
        if (state.stage != Stage.DESIGN or not request
                or (state.run_metadata.get("orchestrator_design_contract") or {}).get("phase") != "existing_specimen"
                or asyncio.current_task() is not getattr(self, "_planning_handoff_task", None)):
            return
        name = loop._agent_name_for_stage(Stage.DESIGN)
        if getattr(state.agent_status.get(name), "state", None) != "waiting_approval":
            return
        key = loop._approval_gate_key(Stage.DESIGN, loop._module_runtime_payload(Stage.DESIGN))
        gate = state.run_metadata.get("runtime_approvals", {}).get(key)
        if (not gate or gate.get("source") != "module_gate"
                or gate.get("binding", {}).get("vision_preparation") != request
                or not run_inputs(self).get("existing_specimen")):
            raise RuntimeError("Missing supplied specimen vision review.")
        while (gate.get("status") == "pending" and state.is_paused and state.stage == Stage.DESIGN
               and self._state is state and state.run_metadata["runtime_approvals"].get(key) is gate
               and not (state.stop_requested or state.safe_stop_requested or state.emergency_stop_requested)):
            await asyncio.sleep(.1)
        if (self._state is not state or state.run_metadata["runtime_approvals"].get(key) is not gate
                or gate.get("decision") != "approved" or not gate.get("approval_id")
                or loop._vision_preparation_approval() != gate["approval_id"]):
            raise RuntimeError("The supplied specimen vision review was interrupted or changed.")
        # Re-enter through the same Guardian, module and camera receipt checks.
        await step_with_scheduled_retries(self, loop)

    async def _run_planning_langgraph_stage(
        self,
        stage: Stage,
        *,
        emit_runtime_events: bool = True,
        run_orchestrator_before_design: bool = False,
        publication_only: bool = False,
        supplied_constraints: dict[str, Any] | None = None,
    ) -> None:
        """Execute one Live GUI planning stage through the configured LangGraph runtime."""
        if stage == Stage.DESIGN:
            await self._publish_initial_lhs_visualization()
        loop = self._new_execution_run_loop(
            interval_seconds=0.0,
            on_event=self._broadcast_event if emit_runtime_events else None,
            run_orchestrator_before_design=run_orchestrator_before_design,
        )
        if stage == Stage.DESIGN and supplied_constraints and not publication_only:
            from app.supplied_handoff import propose
            loop._propose_supplied_input = lambda state: propose(self, state, supplied_constraints)
        if stage == Stage.SPECIMEN and self._state.current_experiment_spec.get("existing_specimen") is True:
            from app.supplied_handoff import matches
            loop._matches_supplied_input = lambda state, record: matches(self, state, record)
        self._state.stage = stage
        await step_with_scheduled_retries(self, loop)
        if stage == Stage.DESIGN:
            from app.workcell_camera import apply as apply_camera_review
            if await apply_camera_review(self, loop):
                if loop._vision_preparation_approval():
                    await step_with_scheduled_retries(self, loop)
                else:
                    raise VisionPreparationHold("The reviewed camera or approval changed before Design.")
            await self._await_supplied_vision_gate(loop)
        while self._state.stage not in {Stage.COMPLETE, Stage.ERROR} and (self._state.run_metadata.get("orchestrator_pending_handoff")
               or self._state.run_metadata.get("orchestrator_waiting_entry")):
            if getattr(self, "_fabrication_peer", False):
                # This private lane has no chat inbox. Return holds to the shared
                # controller instead of polling a snapshot the operator cannot edit.
                from orchestrator.handoff_boundary import waiting_review
                if self._deps.agent_context.owner_current_state() is not self._state:
                    raise RuntimeError("Background printer lane interrupted by workflow controls.")
                if notice := waiting_review(self._state):
                    raise RuntimeError(f"Background printer lane awaits {stage.value} review ({notice['decision']}).")
            if publication_only:
                raise RuntimeError("The Design-only handoff is waiting for Orchestrator review.")
            if self._state.stop_requested or self._state.safe_stop_requested or self._state.emergency_stop_requested:
                break
            await asyncio.sleep(0.25)
            await step_with_scheduled_retries(self, loop)
        self._state = loop._state
        if self._state.is_paused:
            if self._planning_module_approval():
                raise PlanningModuleApprovalPending(f"Waiting for operator approval at {stage.value}.")
            from utils.vision_cycle_runtime import RECEIPT, current_request
            receipt = self._state.run_metadata.get(RECEIPT) or {}
            if stage == Stage.DESIGN and receipt.get("status") == "held" and receipt.get("request") == current_request(self._state):
                raise VisionPreparationHold(receipt["reason"])
            raise RuntimeError(f"Planning LangGraph stage={stage.value} paused for approval.")
        if self._state.stage == Stage.ERROR:
            raise RuntimeError(f"Planning LangGraph stage={stage.value} failed; see runtime events for details.")

    async def _resume_design_publication(self, loop, *, recover_local=False) -> bool:
        from app.design_publication import CURSOR, approved_gate, publish

        state = loop._state
        cursor = state.run_metadata.get(CURSOR)
        if state.stage not in {Stage.DESIGN, Stage.SPECIMEN}:
            return False
        if not cursor:
            records = state.run_metadata.get("runtime_approvals") or {}
            if not records:
                return False
            module = loop._module_runtime_payload(Stage.DESIGN)
            gate = records.get(loop._approval_gate_key(Stage.DESIGN, module)) or {}
            if gate.get("status") != "approved" or not (gate.get("binding") or {}).get("planning_design"):
                return False
            if gate.get("published_design") and state.stage == Stage.SPECIMEN:
                return False
        if state.is_paused and not (recover_local and cursor and cursor.get("local_hold")):
            return True
        try:
            if not cursor:
                raise ValueError("Approved Design has no pending publication checkpoint")
            if state.stage == Stage.DESIGN:
                approved_gate(self, loop, cursor)
                return False
            publish(self, loop, cursor, recover_local=recover_local)
        except (OSError, ValueError, KeyError, IndexError, TypeError, RuntimeError) as exc:
            if cursor and state.stage == Stage.SPECIMEN:
                cursor["local_hold"] = True
            state.is_paused = True
            await self.emit_runtime_event(run_id=state.run_id, event_type="design.publication.held", level="WARNING",
                             message=f"Design publication requires reconciliation: {exc}",
                             payload={"stage": state.stage.value, "approval_id": (cursor or {}).get("approval_id")})
            return True
        if recover_local:
            state.is_paused = False
        del state.run_metadata[CURSOR]
        await self.emit_runtime_event(run_id=state.run_id, event_type="design.publication.completed", message="Approved planning design published",
                         payload={"stage": "design", "specimen_id": state.current_experiment_spec["specimen_id"],
                                  "approval_id": cursor["approval_id"]})
        return True

    async def _run_planning_design_stage(
        self,
        *,
        previous_spec: dict[str, Any] | None,
        design_constraints: dict[str, Any],
        cycle_index: int,
        total_cycles: int,
        emit_handoff: bool,
        publication_only: bool = False,
    ) -> dict[str, Any]:
        previous_spec = deepcopy(previous_spec or {})
        previous_for_display = previous_spec
        design_constraints = deepcopy(design_constraints)
        if emit_handoff:
            await self._append_planning_message(
                {
                    "role": "system",
                    "content": f"SYSTEM_EVENT: HANDOFF\nfrom=GuardianAgent\nto=DesignAgent\ncycle={cycle_index}\nstatus=started",
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "ok": True,
                },
                event_type="planning_handoff",
                message="Planning handoff to DesignAgent started.",
            )
        incoming = self._state.run_metadata.get("orchestrator_incoming_handoff", {})
        source_record = handoff_checkpoint(self._state.run_metadata, incoming["key"], action="read") if incoming.get("key") else {}
        source_valid = (incoming.get("stage") == Stage.DESIGN.value and source_record.get("status") == "consumed"
                        and authorization_matches(self._state, source_record))
        source_request = source_record.get("payload", {}).get("authorization_request", {})
        admitted_constraints = source_request.get("payload", {}).get("constraints")
        derivation = incoming.get("design_input_derivation", {})
        arguments_bound = (previous_spec == source_record.get("payload", {}).get("authorization_scope", {}).get("specimen")
                           and design_constraints == admitted_constraints)
        if derivation.get("source_request") == source_request:
            arguments_bound = arguments_bound or (previous_spec == derivation.get("previous_spec")
                                                  and design_constraints == derivation.get("constraints"))
        source_valid = source_valid and arguments_bound
        boundary = self._state.run_metadata.get("orchestrator_planning_boundary") or {}
        if cycle_index == 1 and "bo_setup_binding" in boundary and not source_valid:
            raise ValueError("Design requires a current handoff for the exact approved BO Setup")
        design_constraints = self._publish_orchestrator_design_contract(
            design_constraints,
            cycle_index=cycle_index,
            total_cycles=total_cycles,
        )
        if cycle_index == 1 and "bo_setup_binding" in design_constraints and not source_valid:
            raise ValueError("Design requires a current handoff for the exact approved BO Setup")
        if "bo_setup_binding" in design_constraints and self._is_planning_test_spec(design_constraints):
            if (design_constraints["bottom_cap_enabled"] or design_constraints["top_cap_enabled"]
                    or design_constraints["skin_thickness_mm"] != 0):
                raise ValueError("Approved Setup conflicts with the cap-free test route; review Setup before Design")
            if total_cycles > 1:
                design_constraints.update(top_bottom_cap=False, require_flat_compression_faces=False,
                                          test_loop_surface_caps_disabled=True)
        effective_constraints = self._design_constraints_for_cycle(design_constraints)
        previous_constraints = previous_spec.get("constraints") if isinstance(previous_spec, dict) and isinstance(previous_spec.get("constraints"), dict) else {}
        if effective_constraints.get("existing_specimen") is True or "geometry_request" in effective_constraints:
            # A new reviewed catalog slot owns its whole geometry and publication.
            previous_spec, previous_constraints = {}, {}
        self._state.stage = Stage.DESIGN
        self._state.current_experiment_spec = {
            **(previous_spec if isinstance(previous_spec, dict) else {}),
            **{key: value for key, value in effective_constraints.items() if key in {"geometry_type", "specimen_size_mm"}},
            "constraints": {**previous_constraints, **effective_constraints},
        }
        if source_valid:
            incoming["materialization"] = {"owner": "planning_design_input",
                "source": deepcopy(source_record["payload"]["authorization_scope"]),
                "scope": authorization_scope(self._state)}
        design_status_times = {name: status.last_run_time for name, status in self._state.agent_status.items()}
        from utils.vision_cycle_runtime import REQUEST, plan_cycle_vision_runtime
        vision_request = plan_cycle_vision_runtime(self._state, self._deps.agent_context, cycle_index)
        if vision_request and getattr(self, "_fabrication_peer", False):
            # The current UTM owner still needs its camera. Carry the reviewed
            # request with the print and run it when that print takes the cell.
            from app.workcell_camera import defer
            defer(self, vision_request)
            vision_request = None
        if vision_request:
            self._state.run_metadata[REQUEST] = vision_request
        else:
            self._state.run_metadata.pop(REQUEST, None)
        try:
            await self._run_planning_langgraph_stage(
                Stage.DESIGN,
                run_orchestrator_before_design=False,
                **({'publication_only': True} if publication_only else
                   {'supplied_constraints': deepcopy(effective_constraints)}
                   if cycle_index == total_cycles == 1 and effective_constraints.get("existing_specimen") is True
                   else {}),
            )
        except PlanningModuleApprovalPending:
            from app.design_publication import remember
            remember(self._state, effective_constraints)
            raise
        module_runtime = self._state.run_metadata.get("module_runtime", {}).get(Stage.DESIGN.value, {})
        design_agent_name = self._planning_stage_role(Stage.DESIGN, module_runtime)
        design_status = self._state.agent_status.get(design_agent_name)
        if (design_status is None or design_status.success is not True
                or not design_status.last_run_time
                or design_status.last_run_time == design_status_times.get(design_agent_name)):
            raise RuntimeError("No successful current Design invocation; previous acceptance cannot be reused.")
        if self._state.stage == Stage.DESIGN:
            raise RuntimeError("Design has not completed; no planning specification can be emitted.")
        design_stage_payload = self._state.run_metadata.get("design_agent_payload")
        if not isinstance(design_stage_payload, dict):
            last_stage_payload = self._state.run_metadata.get("last_stage_payload")
            last_stage_data = last_stage_payload.get("data") if isinstance(last_stage_payload, dict) else {}
            design_stage_payload = last_stage_data if isinstance(last_stage_data, dict) else {}
        design_decision = design_stage_payload.get("design_decision")
        if gate_blocks_execution(design_stage_payload.get("guardian_gate") or {}):
            raise RuntimeError("Guardian blocked the Design handoff; planning cannot continue to Specimen.")
        if isinstance(design_decision, dict) and design_decision.get("status") not in {"accepted", "deterministic_test"}:
            raise RuntimeError("Design decision was not accepted; review its evidence before continuing.")
        base_spec = dict(self._state.current_experiment_spec or {})
        if not base_spec:
            raise RuntimeError("DesignAgent did not return experiment_spec.")
        if publication_only:
            from app.next_design import GeometryTools
            if (not isinstance(self._deps.agent_context.tools, GeometryTools)
                    or self._state.stage != Stage.SPECIMEN or design_decision.get("status") != "accepted"
                    or base_spec.get("geometry_request") != effective_constraints.get("geometry_request")):
                raise ValueError("Next design requires a current, accepted Design Workspace result.")
            return base_spec
        design_model = base_spec.get("model_note", "design_agent")
        experiment_spec = self._planning_design_spec(base_spec, effective_constraints, cycle_index)
        from workspaces.design.campaign import TOKEN, is_campaign
        artifact = None
        if is_campaign(experiment_spec):
            # The controller alone issues this binding. A model or a preceding
            # candidate cannot supply a receipt for the new Design.
            experiment_spec.pop(TOKEN, None)
            state = self._state
            identity = (state.run_id, state.experiment_id)
            artifact = await asyncio.to_thread(self._write_planning_artifacts, deepcopy(experiment_spec),
                                               campaign_identity=identity)
            if (self._state is not state or identity != (state.run_id, state.experiment_id)
                    or state.stop_requested or state.safe_stop_requested):
                raise RuntimeError("Campaign changed during geometry publication")
            experiment_spec[TOKEN] = artifact[TOKEN]
        self._state.current_experiment_spec = experiment_spec
        design_report = dict(design_stage_payload.get("design_report") or {}) if isinstance(design_stage_payload.get("design_report"), dict) else {}
        if design_report:
            if isinstance(experiment_spec.get("design_evaluation"), dict):
                design_report["design_evaluation"] = experiment_spec["design_evaluation"]
            handoff_to_specimen = dict(design_report.get("handoff_to_specimen") or {}) if isinstance(design_report.get("handoff_to_specimen"), dict) else {}
            required = [
                "candidate_id",
                "specimen_id",
                "geometry_type",
                "specimen_size_mm",
                "cell_size_mm",
                "wall_thickness_mm",
                "relative_density",
                "material",
                "printer_profile",
                "slicer_profile_hint",
                "layer_height_mm",
                "expected_mass_g",
                "expected_print_time_min",
            ]
            if experiment_spec.get("existing_specimen") is True:
                required = ["candidate_id", "specimen_id", "specimen_size_mm", "fabrication_route", "cas_scale"]
            elif "geometry_request" in experiment_spec:
                from agents.design.geometry_adapter import REQUIRED_FIELDS
                required = list(REQUIRED_FIELDS)
            missing = [field for field in required if experiment_spec.get(field) in (None, "", [])]
            handoff_to_specimen.update({
                "required_fields_present": not missing,
                "missing_required_fields": missing,
                "authoritative_specimen_id": experiment_spec.get("specimen_id"),
                "authoritative_candidate_id": experiment_spec.get("candidate_id"),
            })
            design_report["handoff_to_specimen"] = handoff_to_specimen
            design_report["selected_experiment_spec"] = {key: experiment_spec.get(key) for key in required if key in experiment_spec}
        design_candidate = dict(design_stage_payload.get("design_candidate") or design_stage_payload.get("handoff_packet") or {}) if isinstance(design_stage_payload.get("design_candidate") or design_stage_payload.get("handoff_packet"), dict) else {}
        if design_candidate:
            design_candidate.update({
                "experiment_spec": experiment_spec,
                "candidate_id": experiment_spec.get("candidate_id"),
                "candidate_fingerprint": experiment_spec.get("candidate_fingerprint"),
                "specimen_id": experiment_spec.get("specimen_id"),
                "status": "ready" if not (design_report.get("handoff_to_specimen", {}) or {}).get("missing_required_fields") else "blocked",
            })
        merge_payload = {"experiment_spec": experiment_spec}
        if isinstance(design_stage_payload.get("design_agent_report"), dict):
            merge_payload["design_agent_report"] = {**design_stage_payload["design_agent_report"],
                                                     "design_evaluation": experiment_spec.get("design_evaluation")}
        if isinstance(design_decision, dict):
            merge_payload["design_decision"] = design_decision
        if design_report:
            merge_payload["design_report"] = design_report
        if design_candidate:
            merge_payload["design_candidate"] = design_candidate
            merge_payload["handoff_packet"] = design_candidate
        for key in ("candidate_ledger", "decisions", "metrics"):
            if key in design_stage_payload:
                merge_payload[key] = design_stage_payload[key]
        self._merge_planning_agent_data(Stage.DESIGN, merge_payload)
        await self._record_planning_orchestrator_transition(
            from_stage=Stage.DESIGN,
            to_stage=Stage.SPECIMEN,
            payload=merge_payload,
        )
        await self._record_planning_orchestrator_followup(
            stage=Stage.DESIGN,
            trigger="post_stage",
            payload=merge_payload,
            next_stage=Stage.SPECIMEN,
        )
        if artifact is None:
            artifact = self._write_planning_artifacts(experiment_spec)
        message_payload: dict[str, Any] = {
            "role": "design_ai",
            "content": self._format_design_cycle_message(
                experiment_spec=experiment_spec,
                previous_spec=previous_for_display,
                cycle_index=cycle_index,
                total_cycles=total_cycles,
            ),
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "model": design_model,
            "ok": True,
            "cycle_index": cycle_index,
            "total_cycles": total_cycles,
            "experiment_spec": experiment_spec,
            "artifacts": artifact,
        }
        if design_report:
            message_payload["design_report"] = design_report
        if design_candidate:
            message_payload["design_candidate"] = design_candidate
        if cycle_index > 1:
            message_payload["artifact_pair"] = self._artifact_pair_payload(
                previous_spec=previous_for_display,
                next_spec=experiment_spec,
                next_artifacts=artifact,
            )
        await self._append_planning_message(
            message_payload,
            event_type="planning_design_result",
            message="DesignAgent generated planning artifacts.",
        )
        return experiment_spec

    def _planning_design_spec(self, base_spec, effective_constraints, cycle_index):
        experiment_spec = self._build_planning_spec(base_spec=base_spec, constraints=effective_constraints)
        if experiment_spec.get("existing_specimen") is True:
            return experiment_spec
        experiment_spec = self._apply_test_cycle_surface_cap_policy(
            experiment_spec,
            cycle_index=cycle_index,
        )
        experiment_spec = DesignAgent.reconcile_planning_evidence(base_spec, experiment_spec)
        return experiment_spec

    def _route_available(self, spec, route):
        from app.specimen_pipeline import pin
        from device_bridges.printer_fleet.dispatch import choose
        from experiments.resource_claims import ClaimStore
        manager = self._bound_printer(None)
        result, _ = choose(manager, {"experiment_spec":pin(spec, route)}, ClaimStore(manager.memory_root))
        return result.get("printer_profile_id") == route["printer"]

    async def _run_planning_specimen_stage(self, experiment_spec: dict[str, Any], *, emit_handoff: bool = True,
                                           defer_wait: bool = False) -> dict[str, Any]:
        from experiments.device_selection import selection
        if not emit_handoff or "experiment_devices" in experiment_spec:
            if experiment_spec.get("experiment_devices", {}) != selection(self._paths.memory_root):
                raise ValueError("Experiment device selection changed. Review the plan again.")
        if emit_handoff:
            await self._append_planning_message(
                {
                    "role": "system",
                    "content": "SYSTEM_EVENT: HANDOFF\nfrom=DesignAgent\nto=SpecimenMakingAgent\nstatus=started",
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "ok": True,
                },
                event_type="planning_handoff",
                message="Planning handoff to Specimen Making Agent started.",
        )
        from app.experiment_library import handoff_hold
        if hold := handoff_hold(self):
            raise ValueError(hold["message"])
        self._state.stage = Stage.SPECIMEN
        self._state.current_experiment_spec = experiment_spec
        self._clear_previous_specimen_tail_state(str(experiment_spec.get("specimen_id") or ""))
        self._state.run_metadata.pop("specimen_result", None)
        await self._run_planning_langgraph_stage(Stage.SPECIMEN)
        specimen_payload = self._state.run_metadata.get("specimen_result", {})
        if not isinstance(specimen_payload, dict) or not specimen_payload:
            status = self._state.agent_status.get("specimen_agent")
            if status and status.success is False:
                detail = status.last_result or "SpecimenMakingAgent failed."
                raise RuntimeError(str(detail))
            raise RuntimeError("SpecimenMakingAgent did not return specimen_result.")
        if specimen_payload.get("requires_operator_input"):
            self._state.stage = Stage.SPECIMEN
            await self._record_pending_specimen_input(specimen_payload)
            await self._record_planning_orchestrator_followup(
                stage=Stage.SPECIMEN,
                trigger="missing_input",
                payload=specimen_payload,
                next_stage=Stage.SPECIMEN,
                level="WARNING",
            )
            return {"pending": True, "specimen": specimen_payload}
        status = self._state.agent_status.get("specimen_agent")
        if specimen_payload.get("ok") is False or (status and status.success is False):
            self._state.stage = Stage.SPECIMEN
            detail = (status.last_result if status else None) or specimen_payload.get("failure_code") or specimen_payload.get("status") or "Specimen fabrication failed"
            raise RuntimeError(str(detail))
        if defer_wait:
            return {"pending": False, "specimen": specimen_payload}
        from app.device_recovery import retire
        try:
            completion_wait = await self._await_specimen_printer_completion_before_vision(experiment_spec, specimen_payload)
        finally:
            retire(self)
        return await self._finish_planning_specimen(experiment_spec, specimen_payload, completion_wait)

    async def _finish_planning_specimen(self, experiment_spec, specimen_payload, completion_wait):
        if completion_wait:
            specimen_payload = self._apply_printer_completion_wait_to_specimen(specimen_payload, completion_wait)
            self._state.run_metadata["specimen_result"] = specimen_payload
            fabrication_report = specimen_payload.get("fabrication_report")
            if isinstance(fabrication_report, dict):
                self._state.run_metadata["fabrication_report"] = fabrication_report
                self._state.run_metadata["specimen_fabrication_report"] = fabrication_report
            fabricated = specimen_payload.get("specimen_fabricated")
            if isinstance(fabricated, dict):
                self._state.run_metadata["specimen_fabricated"] = fabricated
        next_stage = self._planning_tail_start_stage() or Stage.COMPLETE
        await self._record_planning_orchestrator_transition(
            from_stage=Stage.SPECIMEN,
            to_stage=next_stage,
            payload=specimen_payload,
        )
        await self._record_planning_orchestrator_followup(
            stage=Stage.SPECIMEN,
            trigger="post_stage",
            payload=specimen_payload,
            next_stage=next_stage,
        )
        specimen_artifacts = self._write_planning_artifacts(experiment_spec, specimen_result=specimen_payload)
        await self._append_planning_message(
            {
                "role": "printer_ai",
                "content": self._format_specimen_runtime_message(experiment_spec, specimen_payload),
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "model": "specimen_agent",
                "ok": True,
                "specimen": specimen_payload,
                "specimen_artifacts": specimen_artifacts,
                "render_artifacts": False,
            },
            event_type="planning_specimen_result",
            message="SpecimenMakingAgent completed Specimen Making Agent handoff preparation.",
        )
        return {"pending": False, "specimen": specimen_payload}

    async def _run_planning_cycle_series(
        self,
        *,
        first_spec: dict[str, Any],
        design_constraints: dict[str, Any],
        start_cycle: int = 1,
        resume_tail_stage: Stage | None = None,
        start_with_design: bool = False,
    ) -> dict[str, Any]:
        if resume_tail_stage == Stage.EQUIPMENT and (self._state.run_metadata.get('equipment_tail_recovery') or {}).get('status') == 'ready':
            from app.equipment_tail_recovery import continue_tail
            return await continue_tail(self, first_spec, start_cycle)
        if resume_tail_stage is not None and self._state.run_metadata.get("archived_postprocessing_request"):
            from app.run_recovery import continue_archived_postprocessing
            return await continue_archived_postprocessing(self, first_spec=first_spec,
                design_constraints=design_constraints, start_cycle=start_cycle)
        if start_cycle <= 1 and resume_tail_stage is None:
            already_reset = bool(self._state.run_metadata.pop("_planning_workflow_controls_reset", False))
            if not already_reset:
                self._reset_planning_workflow_controls()
        from orchestrator.cycle_progress import planned_cycles
        bound = planned_cycles(self._state)
        total_cycles = bound or self._planning_cycle_limit(first_spec)
        if (bound and total_cycles > 1 and self._state.mode.value == "live"
                and not self._is_planning_test_cycle(first_spec)
                and (self._state.run_metadata.get("orchestrator_planning_boundary") or {}).get("workcell_review_required")):
            # Multi-printer campaigns are owned by specimen_pipeline.run. Never
            # replace a durable queue with a new sequential fabrication series.
            return dict(ok=False, status="blocked", message="Resume the reviewed specimen queue.")
        if type(start_cycle) is not int or not 1 <= start_cycle <= total_cycles:
            return dict(ok=False, status="blocked", message="Cycle is outside the admitted experiment plan.")
        # Direct test handoffs may enter here without the initial Design
        # admission. Pin the same resolved count for Guardian and recovery
        # before any stage runs. Never replace a reviewed series on resume.
        if bound is None and self._is_planning_test_cycle(first_spec):
            self._record_cycle_budget(total_cycles, mode="test", source="planning_runtime")
        static_design_constraints = self._closed_loop_static_design_constraints(design_constraints)
        current_spec = first_spec
        packet = self._state.run_metadata.get("specimen_result") or {}
        if (not start_with_design and resume_tail_stage is None
                and (packet.get("print_result") or {}).get("support_free_trial")):
            # SPC verifies and may replace a draft with its exact published
            # geometry. Do not restore the pre-slicing draft over that result.
            from app.specimen_pipeline import validate_packet
            current_spec = validate_packet(self._state, first_spec, first_spec["fabrication_route"], packet)
        previous_spec: dict[str, Any] | None = None if start_cycle == 1 else dict(first_spec)
        last_tail: dict[str, Any] = {"ok": True, "decision": "continue", "message": "Planning cycle started."}
        if resume_tail_stage == Stage.EQUIPMENT and self._state.run_metadata.pop("recovery_resume_stage", None) == "vision":
            resume_tail_stage = Stage.VISION

        for cycle_index in range(start_cycle, total_cycles + 1):
            self._store_planning_resume_context(
                goal=self._state.active_goal,
                current_spec=current_spec,
                design_constraints=static_design_constraints,
                cycle_index=cycle_index,
                total_cycles=total_cycles,
                phase="cycle_start",
            )
            if cycle_index > start_cycle or start_with_design:
                self._store_planning_resume_context(
                    goal=self._state.active_goal,
                    current_spec=current_spec,
                    design_constraints=static_design_constraints,
                    cycle_index=cycle_index,
                    total_cycles=total_cycles,
                    phase="design",
                )
                current_spec = await self._run_planning_design_stage(
                    previous_spec=previous_spec,
                    design_constraints=static_design_constraints,
                    cycle_index=cycle_index,
                    total_cycles=total_cycles,
                    emit_handoff=True,
                )
                limit = self._state.run_metadata.get("recovery_design_limit") or {}
                if (limit.get("run_id") == self._state.run_id
                        and limit.get("requested_by") == "operator"
                        and limit.get("cycle_index") == cycle_index):
                    self._store_planning_resume_context(
                        goal=self._state.active_goal, current_spec=current_spec,
                        design_constraints=static_design_constraints, cycle_index=cycle_index,
                        total_cycles=total_cycles, phase="specimen")
                    self._state.is_paused = True
                    self._state.stage = Stage.DESIGN
                    limit["reached"] = True
                    self._state.run_metadata["completed_recovery_design_limit"] = dict(limit)
                    self._state.run_metadata.pop("recovery_design_limit", None)
                    return {"ok": True, "decision": "paused_after_design",
                            "message": "Requested next design completed; fabrication not started.",
                            "specimen_id": current_spec.get("specimen_id")}
                self._store_planning_resume_context(
                    goal=self._state.active_goal,
                    current_spec=current_spec,
                    design_constraints=static_design_constraints,
                    cycle_index=cycle_index,
                    total_cycles=total_cycles,
                    phase="specimen",
                )
                specimen = await self._run_planning_specimen_stage(current_spec)
                if specimen.get("pending"):
                    return {
                        "ok": True,
                        "message": "SpecimenMakingAgent waiting for operator input.",
                        "decision": "pending_operator_input",
                    }

            self._store_planning_resume_context(
                goal=self._state.active_goal,
                current_spec=current_spec,
                design_constraints=static_design_constraints,
                cycle_index=cycle_index,
                total_cycles=total_cycles,
                phase="tail",
            )
            last_tail = await self._run_planning_loop_tail(
                current_spec,
                cycle_index=cycle_index,
                total_cycles=total_cycles,
                **({"resume_stage": resume_tail_stage}
                   if cycle_index == start_cycle and resume_tail_stage is not None else {}),
            )
            if not bool(last_tail.get("ok", False)):
                return last_tail
            intervention = self._state.run_metadata.get("vision_operator_intervention")
            unresolved_utm_verification = bool(
                isinstance(intervention, dict)
                and intervention.get("schema") == INTERVENTION_SCHEMA
                and intervention.get("run_id") in (None, "", self._state.run_id)
                and intervention.get("checkpoint") == "utm_post_place"
                and intervention.get("status") in {"retrying", "waiting_for_specimen"}
            )
            if unresolved_utm_verification:
                self._state.stage = Stage.VISION
                return {
                    **last_tail,
                    "ok": True,
                    "decision": "pending_vision_verification",
                    "message": "UTM placement verification must succeed before the next design cycle.",
                }
            decision = last_tail.get("decision")
            if not decision:
                return {**last_tail, "ok": False, "decision": "error",
                        "message": "The completed tail did not report a Guardian decision."}
            if decision != "continue":
                return last_tail
            previous_spec = dict(current_spec)

        return last_tail

    @_reserve_run_start
    async def _handoff_planning_to_design(
        self,
        *,
        goal: str | None,
        constraints: dict[str, Any],
        new_series: bool = True,
        workcell_inputs: dict | None = None,
    ) -> dict[str, Any]:
        """Call DesignAgent for planning-only candidate generation and emit handoff chat messages."""
        if self._admitting_execution or (self._run_task and not self._run_task.done()):
            return {"ok": False, "status": "busy", "message": "Run already active."}
        revision = self._test_input_revision
        if self._planning_handoff_active() and asyncio.current_task() is not self._planning_handoff_task:
            return {"ok": False, "message": "Planning handoff already active."}
        constraints = deepcopy(constraints)  # Pin caller-owned inputs before any await.
        resuming = None if new_series else self._state.run_metadata.get("orchestrator_planning_boundary")
        if "design_agent" not in {row["owner"] for row in self._planning_setup_catalog().bindings()}:
            return {"ok": False, "status": "blocked", "failure_code": "DESIGN_MODULE_INACTIVE",
                    "message": "Design is not included in the applied graph. Add and apply its module before requesting design generation."}
        plc_rejection = await self._plc_service_start_rejection()
        if plc_rejection is not None:
            return plc_rejection
        active_safety_sources = sorted(self._active_safety_sources())
        if self._state.emergency_stop_requested or active_safety_sources:
            return {
                "ok": False,
                "status": "blocked",
                "failure_code": "SAFETY_LATCH_ACTIVE",
                "message": "Planning cannot start while an emergency safety latch is active.",
                "active_safety_sources": active_safety_sources,
                "state": self._state.model_dump(mode="json"),
            }
        setup_store, setup_proposals = self._capture_pending_setup() if new_series else (None, [])
        setup_rejection = await self._setup_admission_rejection(self._retained_setup_hold())
        if setup_rejection is not None:
            return setup_rejection
        if revision != self._test_input_revision or self._state.emergency_stop_requested or self._active_safety_sources():
            return {"ok": False, "status": "blocked", "message": "Control changed during admission."}
        from app.experiment_library import handoff_hold
        if hold := handoff_hold(self):
            return hold
        if new_series:
            if rejection := self._new_series_rejection():
                return rejection
            self._reset_planning_workflow_controls()
        previous = self._state.run_metadata.get("experimental_setup_source", {}).get("settings")
        if new_series and (setup_proposals or previous or self._state.stage == Stage.COMPLETE):
            # Only this explicit new-series entry allocates new execution inputs.
            # Continuations/retry/teleop/next BO cycle never call this activation.
            old = self._state
            preferences = {key: deepcopy(old.run_metadata[key]) for key in
                ("bo_settings", "test_mode_profile", "execution_policy", "runtime_graph") if key in old.run_metadata}
            # A previous cycle can have materialized its pinned settings in the
            # planning preferences. Reload those options, not unrelated controls.
            if target := run_target(old, "bo"):
                from agents.bo.agent import BOAgent
                group = self._settings_registry.get("bo")
                saved = group.project(group.observe(target).values)
                campaign = preferences.setdefault("bo_settings", {})
                campaign.update({k: v for k, v in saved.items() if k in campaign})
                if "benchmark_strategy" in campaign:
                    campaign["benchmark_strategy"] = BOAgent.BENCHMARK_STRATEGY_MAP.get(saved["strategy"], saved["strategy"])
            if target := run_target(old, "test_mode"):
                profile = preferences.get("test_mode_profile")
                if isinstance(profile, dict) and "total_cycles" in profile:
                    group = self._settings_registry.get("test_mode")
                    profile["total_cycles"] = group.observe(target).values["total_cycles"]
            from workspaces.design.setup_domain import is_catalog_domain
            if is_catalog_domain((preferences.get("bo_settings") or {}).get("parameter_space")):
                # A confirmed catalog domain belongs only to the run that consumed its Setup receipt.
                preferences["bo_settings"].pop("parameter_space")
            if old.stage == Stage.COMPLETE:
                # A completed run's resolved devices and cycle count are not
                # preferences for the next admission.
                preferences.pop("test_mode_profile", None)
                preferences.pop("execution_policy", None)
            retained_profile = preferences.get("test_mode_profile")
            profile_id = self._specimen_printer_path(constraints) or (
                str(retained_profile.get("profile_id") or "") if isinstance(retained_profile, dict) else "")
            # Live GUI test requests intentionally retain LIVE execution mode.
            # Use the existing test-handoff marker for naming only.
            naming_mode = "test" if self._is_live_gui_test_handoff_spec(constraints) else old.mode.value
            self._logger_bundle = self._new_logger_bundle(run_purpose(naming_mode, profile_id))
            self._state = self._new_state(mode=old.mode)
            self._state.run_metadata.update(preferences)
            # Admission already reset the previous controls. A second reset
            # after Design would erase a stop received by this new run.
            self._state.run_metadata["_planning_workflow_controls_reset"] = True
            self._state.fault_injection = deepcopy(old.fault_injection)
            self._state.active_goal = goal or old.active_goal
            setup_rejection = await self._setup_admission_rejection(
                await self._activate_captured_setup(setup_store, setup_proposals))
            if setup_rejection is not None:
                return setup_rejection
        else:
            self._state.active_goal = goal or self._state.active_goal
        try:
            if resuming and resuming.get("workcell_review_required"):
                from app.workcell_review import run_inputs
                if (resuming is not self._state.run_metadata.get("orchestrator_planning_boundary")
                        or resuming.get("key") != f"{self._state.run_id}:planning-design:{resuming.get('task_id')}"
                        or resuming.get("experiment_id") != self._state.experiment_id
                        or resuming.get("goal") != self._state.active_goal
                        or (constraints and constraints != resuming["constraints"])):
                    raise ValueError("The initial workcell review belongs to a different experiment or plan.")
                # Before Design an interrupted request may have no specimen or
                # derived constraints. Only the admitted boundary owns them.
                constraints = deepcopy(resuming["constraints"])
                workcell_inputs = run_inputs(self)
            constraints = self._reviewed_run_inputs(constraints, workcell_inputs)
        except ValueError as exc:
            return {"ok": False, "status": "blocked", "failure_code": "SETTINGS_PLAN_CONFLICT", "message": str(exc)}
        goal_rejection = self._research_goal_rejection()
        if goal_rejection is not None:
            return goal_rejection
        boundary = self._state.run_metadata.get("orchestrator_planning_boundary")
        if new_series or not isinstance(boundary, dict):
            task_id = uuid4().hex
            boundary = {"task_id": task_id, "key": f"{self._state.run_id}:planning-design:{task_id}",
                        "experiment_id": self._state.experiment_id,
                        "goal": self._state.active_goal, "constraints": deepcopy(constraints),
                        "previous_spec": deepcopy(self._state.current_experiment_spec or {}), "status": "reviewing"}
            if setup_proposals:
                from orchestrator.setup_design_space import approved_bo_space
                _, binding = approved_bo_space(self._state, self._planning_session_id, self._setup_store,
                                               memory_root=self._paths.memory_root)
                if binding:
                    boundary["bo_setup_binding"] = binding
            self._state.run_metadata["orchestrator_planning_boundary"] = boundary
            # This binding is never sourced from model output, Setup or chat history.
            from app.workcell_review import bind_run
            bind_run(self, boundary, workcell_inputs)
            self._workcell_review = (None, 0, {})
        total_cycles = self._bind_planning_cycle_contract(constraints)
        # Existing planning caller bypasses Design's module pre-step. Review here
        # and pass the same incoming authorization through the actual RunLoop.
        catalog = self._run_owner_catalog()
        if new_series:
            pin_presentation(self)
        prepared_decision = None
        if any(binding["owner"] == self._deps.orchestrator_agent_name and binding.get("executable")
               for binding in catalog.describe(self._state, self._deps.agent_context)):
            key = boundary["key"]
            try:
                record = await review_handoff(state=self._state, ctx=self._execution_context_for_owner(self._deps.orchestrator_agent_name, Stage("orchestrator")),
                    registry=self._deps.agent_registry, catalog=catalog, key=key,
                    candidate=Stage.DESIGN.value, payload={"goal": self._state.active_goal, "constraints": constraints},
                    settings=self._execution_orchestrator_settings, agent_name=self._deps.orchestrator_agent_name)
            except asyncio.CancelledError:
                boundary["status"] = "deferred"
                raise
            resume_admitted = not new_series and record.get("status") == "consumed" and not boundary.get("design_started")
            if record.get("status") != "prepared" and not resume_admitted:
                boundary["status"] = "deferred" if record.get("status") != "consumed" else "consumed"
                return {"ok": False, "status": "deferred", "message": "Orchestrator handoff awaits review.",
                        "session": self.planning_snapshot()}
            if not resume_admitted and not handoff_checkpoint(self._state.run_metadata, key, action="consume")["consume_now"]:
                return {"ok": False, "status": "consumed", "message": "Handoff already consumed."}
            self._state.run_metadata["orchestrator_incoming_handoff"] = {
                "key": key, "run_id": self._state.run_id, "loop": self._state.loop_count, "stage": Stage.DESIGN.value}
            prepared_decision = record.get("payload", {}).get("decision")
        boundary["status"] = "consumed"
        clock = self._state.run_metadata.get("run_clock") or {}
        if new_series or clock.get("run_id") != self._state.run_id or not clock.get("started_at"):
            self._state.run_metadata["run_clock"] = {
                "run_id": self._state.run_id,
                "started_at": datetime.now(timezone.utc).isoformat(),
                "source": "workflow_trigger_accepted",
            }
        await self._append_planning_message(
            {
                "role": "orchestrator",
                "content": "SYSTEM_EVENT: WORKFLOW_TRIGGER_ACCEPTED\nstatus=started",
                "timestamp": self._state.run_metadata["run_clock"]["started_at"],
                "run_id": self._state.run_id,
                "model": "orchestrator_plan",
                "ok": True,
            },
            event_type="planning_message",
            message="Orchestrator approved DesignAgent -> Specimen Making Agent handoff.",
        )
        await self._append_planning_message(
            {
                "role": "system",
                "content": "SYSTEM_EVENT: HANDOFF\nfrom=OrchestratorAgent\nto=DesignAgent\nstatus=started",
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "ok": True,
            },
            event_type="planning_handoff",
            message="Planning handoff to DesignAgent started.",
        )
        await self._record_planning_orchestrator_transition(
            from_stage=self._state.stage if self._state.stage not in {Stage.COMPLETE, Stage.ERROR} else Stage.IDLE,
            to_stage=Stage.DESIGN,
            payload={"goal": self._state.active_goal, "constraints": constraints},
            prepared_decision=prepared_decision,
        )
        await self._record_planning_orchestrator_followup(
            stage=Stage.IDLE,
            trigger="mission_intake_complete",
            payload={"goal": self._state.active_goal, "constraints": constraints},
            next_stage=Stage.DESIGN,
        )

        return await self._continue_admitted_series(boundary, total_cycles, prepared_decision, new_series, workcell_inputs)

    async def _continue_admitted_series(self, boundary, total_cycles, prepared_decision, new_series, workcell_inputs):
        """Give the controller ownership of physical work, including a resumed initial review."""
        from experiments import support_free
        from orchestrator.state import Mode
        constraints = boundary["constraints"]
        inputs = workcell_inputs or {}
        supplied = constraints.get("existing_specimen") is True and inputs.get("existing_specimen") is True
        schedule = inputs.get("schedule") or {}
        target = constraints.get("printer_profile_id")
        if (schedule.get("paired_selection") and schedule["paired_selection"] == constraints.get("printer_selection")
                and schedule.get("limit") == total_cycles):
            target = (inputs.get(support_free.KEY) or {}).get("printer")
        retained = support_free.active(self._state) and support_free.admitted(inputs, target)
        # Chat may finish the original review after the request that opened it returned.
        # Already scheduled handoffs keep their existing task and cancellation path.
        resume_initial = (not new_series and self._state.mode == Mode.LIVE
                          and self._state.run_metadata.get("orchestrator_planning_boundary") is boundary
                          and boundary.get("status") == "consumed" and not boundary.get("design_started"))
        if (new_series or resume_initial) and (supplied or retained) and not self._planning_handoff_active():
            task = asyncio.create_task(self._run_admitted_series(boundary, total_cycles, prepared_decision))
            self._set_planning_handoff_task(task)
            return {"ok": True, "status": "started", "run_id": self._state.run_id,
                    "session": self.planning_snapshot()}
        return await self._run_admitted_series(boundary, total_cycles, prepared_decision)

    async def _run_admitted_series(self, boundary, total_cycles, prepared_decision, *, rs_retry=None):
        from app.experiment_library import handoff_hold
        from app.rs_startup import before_fabrication, design_and_inspect, PreparationError, hold_preparation
        outcome = {}
        try:
            if (self._state.run_metadata.get("orchestrator_planning_boundary") is not boundary
                    or self._state.stop_requested or self._state.safe_stop_requested or self._state.emergency_stop_requested
                    or self._active_safety_sources()):
                return {"ok": False, "status": "blocked", "message": "Run changed or stopped after admission."}
            initial_view = None
            if rs_retry is None:
                design_constraints = deepcopy(boundary["constraints"])
                geometry_hint = self._normalize_planning_geometry_type(design_constraints.get("geometry_type"))
                if geometry_hint:
                    design_constraints["geometry_type"] = geometry_hint
                    design_constraints["preferred_geometry_type"] = self._normalize_planning_geometry_type(
                        design_constraints.get("preferred_geometry_type") or geometry_hint
                    ) or geometry_hint
                previous_spec = deepcopy(boundary["previous_spec"])
                design_constraints = self._seed_initial_bo_design_constraints(
                    design_constraints,
                    total_cycles=total_cycles,
                )
                incoming = self._state.run_metadata.get("orchestrator_incoming_handoff", {})
                if incoming.get("key") == boundary["key"] and prepared_decision:
                    source = handoff_checkpoint(self._state.run_metadata, boundary["key"], action="read")
                    incoming["design_input_derivation"] = {
                        "source_request": deepcopy(source["payload"]["authorization_request"]),
                        "previous_spec": deepcopy(previous_spec), "constraints": deepcopy(design_constraints)}
                if hold := handoff_hold(self):
                    return hold
                boundary["design_started"] = True
                experiment_spec, initial_view = await design_and_inspect(
                    self, self._run_planning_design_stage,
                    previous_spec=previous_spec,
                    design_constraints=design_constraints,
                    cycle_index=1,
                    total_cycles=total_cycles,
                    emit_handoff=False,
                )
            else:
                experiment_spec = self._state.current_experiment_spec
                design_constraints = rs_retry.constraints
            from app.workcell_review import run_inputs
            from app.specimen_pipeline import run as pipeline_run
            state = self._state
            try:
                if initial_view is not None:
                    await before_fabrication(self, experiment_spec, initial_view=initial_view)
                else:
                    await before_fabrication(self, experiment_spec)
            except PreparationError:
                if self._state is state:
                    hold_preparation(self, boundary, experiment_spec, design_constraints, total_cycles)
                raise
            from app import virtual_series
            schedule = run_inputs(self).get("schedule")
            if virtual_series.parallel_virtual(boundary["constraints"], state):
                tail = await virtual_series.run(self, experiment_spec, design_constraints, total_cycles)
            elif schedule and total_cycles > 1:
                tail = await pipeline_run(self, schedule, experiment_spec, design_constraints)
            else:
                # Store the same continuation as subsequent cycles before the first printer call.
                self._store_planning_resume_context(
                    goal=self._state.active_goal, current_spec=experiment_spec,
                    design_constraints=design_constraints, cycle_index=1,
                    total_cycles=total_cycles, phase="specimen",
                )
                specimen = await self._run_planning_specimen_stage(experiment_spec)
                if specimen.get("pending"):
                    self._schedule_post_run_vllm_transition()
                    return {
                        "ok": True,
                        "pending": True,
                        "message": "SpecimenMakingAgent waiting for operator input.",
                        "session": self.planning_snapshot(),
                    }

                tail = await self._run_planning_cycle_series(
                    first_spec=experiment_spec,
                    design_constraints=design_constraints,
                    start_cycle=1,
                )
            ok = bool(tail.get("ok", False))
            message = str(tail.get("message", "Planning handoff chain completed."))
            # A successful handoff can leave Guardian or an operator review open.
            outcome = {key: tail[key] for key in ("decision", "planned_final_stop", "status", "pending")
                       if key in tail}
        except PreparationError as exc:
            ok, message = False, str(exc)
            if self._state.is_paused and getattr(self, "_pending_rs_fabrication", None):
                outcome = dict(status="blocked", failure_code="RS_PREPARATION_BLOCKED")
                message += " Resume to recheck services and continue with this design."
            entry = {"role": "manipulation_ai", "content": message, "ok": False,
                     "timestamp": datetime.now(timezone.utc).isoformat()}
            try:
                await self._append_planning_message(
                    entry, event_type="planning_manipulation_result", level="ERROR", message=message)
            finally:
                if (rs_retry is not None and outcome.get("failure_code") == "RS_PREPARATION_BLOCKED"
                        and self._state is state and state.run_metadata.get("rs_preparation_restore")):
                    from app.rs_checkpoint import record_rejection
                    record_rejection(self, state, entry)
        except VisionPreparationHold as hold:
            return {"ok": False, "status": "blocked", "failure_code": "VISION_PREPARATION_HELD",
                    "message": str(hold), "session": self.planning_snapshot()}
        except PlanningModuleApprovalPending as wait:
            return {"ok": True, "status": "awaiting_approval", "message": str(wait),
                    "session": self.planning_snapshot()}
        except Exception as exc:
            await self._append_planning_message(
                {
                    "role": "design_ai",
                    "content": (
                        "Planning handoff 실패했습니다.\n"
                        f"error={exc.__class__.__name__}: {exc}"
                    ),
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "ok": False,
                },
                event_type="planning_design_result",
                level="ERROR",
                message="Planning handoff chain failed.",
            )
            ok = False
            message = "Planning handoff chain failed."

        self._schedule_post_run_vllm_transition()
        return {"ok": ok, "message": message, **outcome, "session": self.planning_snapshot()}

    @staticmethod
    def _runtime_value(value: Any, default: str = "n/a") -> str:
        if value in (None, "", []):
            return default
        if isinstance(value, (dict, list)):
            return json.dumps(value, ensure_ascii=False)
        return str(value)

    @staticmethod
    def _runtime_command(value: Any) -> str:
        if not isinstance(value, list) or not value:
            return "n/a"
        return " ".join(str(item) for item in value)

    @staticmethod
    def _runtime_step_lines(step_trace: Any) -> list[str]:
        if not isinstance(step_trace, list) or not step_trace:
            return ["- n/a"]
        lines: list[str] = []
        for item in step_trace:
            if not isinstance(item, dict):
                continue
            step = str(item.get("step", "UNKNOWN"))
            status = str(item.get("status", "unknown"))
            detail = item.get("detail")
            suffix = f" ({detail})" if detail not in (None, "") else ""
            lines.append(f"- [{status}] {step}{suffix}")
        return lines or ["- n/a"]
