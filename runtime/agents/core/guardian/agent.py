"""
File purpose:
- Validate run safety, detect anomalies, and decide continue/retry/stop actions.

Key classes/functions:
- GuardianAgent

Inputs/outputs:
- Input: device health, observation anomalies, retry counters
- Output: guardian decision and safety summary

Dependencies:
- knowledge.failure_memory.FailureMemory

Modification guide:
- Safe places to edit: decision thresholds
- Risky places to edit: action values consumed by transitions
- Related files: orchestrator/transitions.py, policies/safe_stop_policy.py
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from agents.base_agent import AgentContext, AgentResult, BaseAgent
from utils.agent_artifact_archive import archive_agent_run
from knowledge.failure_memory import FailureRecord
from orchestrator.runtime_defaults import TEST_MODE_LOOP_CYCLES
from orchestrator.cycle_progress import is_final_review, planned_cycles
from orchestrator.state import OrchestratorState
from agents.core.guardian.decision import run_guardian_advisory
from policies.guardian_recovery import recovery_plan


class GuardianAgent(BaseAgent):
    """Applies run safety and consistency checks."""

    name = "guardian_agent"
    TEST_LOOP_CYCLE_LIMIT = TEST_MODE_LOOP_CYCLES
    _UNHEALTHY_DEVICE_STATES = {
        "error",
        "fault",
        "failed",
        "offline",
        "disconnected",
        "unknown",
        "emergency",
        "stopped",
        "blocked",
        "blocking",
        "critical",
    }

    def plan_contract(self) -> dict[str, Any]:
        from agents.core.guardian.plan import guardian_plan_contract

        return guardian_plan_contract()

    def resolve_plan(self, state: OrchestratorState) -> dict[str, Any]:
        from agents.core.guardian.plan import resolve_guardian_plan

        return resolve_guardian_plan(state)

    def validate_plan(self, plan: dict[str, Any], state: OrchestratorState) -> dict[str, Any]:
        from agents.core.guardian.plan import validate_guardian_plan

        return validate_guardian_plan(plan, state)

    def validate_plan_declaration(self, plan: dict[str, Any], state: OrchestratorState) -> dict[str, Any]:
        from agents.core.guardian.plan import validate_guardian_plan_declaration

        return validate_guardian_plan_declaration(plan, state)

    def execution_catalog(self):
        from agents.core.guardian.execution import guardian_execution_catalog

        return guardian_execution_catalog(self)

    @classmethod
    def core_module(cls):
        from agents.core.guardian.module import CORE_MODULE

        return CORE_MODULE

    @archive_agent_run
    async def run(self, state: OrchestratorState, ctx: AgentContext) -> AgentResult:
        return await self._execute(state, ctx)

    async def _execute(self, state: OrchestratorState, ctx: AgentContext) -> AgentResult:
        from agents.core.guardian.execution import default_guardian_execution_graph, execute_guardian_graph
        from agents.execution_graph import execution_event_emitter, execution_graph_from_context

        execution = await execute_guardian_graph(
            self,
            state,
            ctx,
            graph=execution_graph_from_context(ctx, "guardian", default_guardian_execution_graph),
            emit=execution_event_emitter(ctx),
        )
        if not isinstance(execution.result, AgentResult):
            raise RuntimeError("Guardian execution graph completed without AgentResult")
        return execution.result

    async def _run_task(self, state: OrchestratorState, ctx: AgentContext) -> AgentResult:
        from agents.core.guardian.plan import resolve_runtime_guardian_plan

        plan_settings, owner_plan = resolve_runtime_guardian_plan(state, ctx)
        spec_payload = state.current_experiment_spec if isinstance(state.current_experiment_spec, dict) else {}
        anomaly_detected = bool(state.latest_observations.get("anomaly", False))
        uncertainty = (None if state.latest_analysis.get("uncertainty_status", {}).get("status") == "not_estimated"
                       else self._safe_float(state.latest_analysis.get("uncertainty"), 0.0))
        retry_pressure = int(sum(max(0, int(v)) for v in state.retry_counters.values()))

        recent_failures = ctx.failure_memory.recent(limit=30)
        design_validation = self._validate_design_spec(spec_payload, recent_failures, state=state)
        health_validation = self._resolve_device_health(state, ctx)
        consistency = self._consistency_check(
            spec=spec_payload,
            latest_analysis=state.latest_analysis,
            latest_observations=state.latest_observations,
            uncertainty=uncertainty,
            retry_pressure=retry_pressure,
        )
        graph_gate_pressure = self._resolve_graph_gate_pressure(state, rechecking=True)

        policy_note, delivery = await run_guardian_advisory(
            state,
            ctx,
            anomaly_detected=anomaly_detected,
            uncertainty=uncertainty,
            retry_pressure=retry_pressure,
            design_validation=design_validation,
            health_validation=health_validation,
            graph_gate_pressure=graph_gate_pressure,
            consistency=consistency,
            advisory_evidence_context=plan_settings.get("advisory_evidence_context"),
        )

        decision = "continue"
        action = "continue"
        reason = ("Device health unavailable; no new confirmation." if health_validation["status"] == "unknown"
                  else "Safety checks passed.")
        termination = {}

        if state.emergency_stop_requested or state.safe_stop_requested or state.stop_requested:
            decision = "stop"
            action = "safe_stop"
            reason = "Operator requested stop."
        elif design_validation["status"] == "fail":
            decision = "stop"
            action = "safe_stop"
            reason = f"Design validation failed: {design_validation['reject_reasons'][0]}"
            ctx.failure_memory.add(
                FailureRecord(
                    stage="guardian",
                    failure_type="guardian_design_validation",
                    context={
                        "candidate_id": str(spec_payload.get("candidate_id", "")),
                        "specimen_id": str(spec_payload.get("specimen_id", "")),
                        "geometry_type": str(spec_payload.get("geometry_type", "")),
                        "reject_reasons": design_validation["reject_reasons"][:3],
                        "loop_count": state.loop_count,
                    },
                )
            )
        elif health_validation["status"] == "fail":
            decision = "stop"
            action = "safe_stop"
            reason = f"Device health check failed: {', '.join(health_validation['unhealthy_devices'])}"
            ctx.failure_memory.add(
                FailureRecord(
                    stage="guardian",
                    failure_type="device_unhealthy",
                    context={
                        "unhealthy_devices": health_validation["unhealthy_devices"],
                        "loop_count": state.loop_count,
                    },
                )
            )
        elif graph_gate_pressure["status"] == "fail" and graph_gate_pressure.get("recommended_action") == "safe_stop":
            decision = "stop"
            action = "safe_stop"
            reason = f"Guardian graph-wide gate requested safe stop: {graph_gate_pressure.get('primary_reason') or 'gate_blocked'}"
            ctx.failure_memory.add(
                FailureRecord(
                    stage="guardian",
                    failure_type="guardian_gate_safe_stop",
                    context={
                        "active_gates": graph_gate_pressure.get("active_gates", [])[:5],
                        "loop_count": state.loop_count,
                    },
                )
            )
        elif (state.mode.value == "test" and planned_cycles(state) is None
              and state.loop_count >= self.TEST_LOOP_CYCLE_LIMIT - 1):
            decision = "stop"
            termination = {"termination_kind": "cycle_budget"}
            action = "safe_stop"
            reason = f"Test run reached planned {self.TEST_LOOP_CYCLE_LIMIT}-cycle loop cap."
        elif graph_gate_pressure["status"] == "fail":
            decision = "continue"
            action = "recover"
            reason = f"Guardian graph-wide gate blocked progression: {graph_gate_pressure.get('primary_reason') or 'gate_blocked'}"
        elif consistency["status"] == "fail":
            decision = "continue"
            action = "recover"
            reason = f"Consistency risk detected: {consistency['issues'][0]}"
        elif anomaly_detected:
            decision = "continue"
            action = "recover"
            reason = "Recovery suggested; continue with caution."
        elif retry_pressure >= 3 or (uncertainty is not None and uncertainty >= 0.3) or consistency["status"] == "warning":
            decision = "continue"
            action = "retry"
            reason = "Retry recommended due uncertainty/retry pressure."
        elif state.mode.value == "test" and is_final_review(state):
            decision = "stop"
            termination = {"termination_kind": "cycle_budget"}
            action = "safe_stop"
            reason = f"Test run reached planned {planned_cycles(state)}-cycle loop cap."

        recovery = self._recovery_evidence(state, ctx, health_validation)
        return AgentResult(
            success=True,
            summary=f"Guardian decision: {decision} ({action})",
            data={
                "guardian": {
                    "decision": decision,
                    **termination,
                    "reason": reason,
                    "policy_note": policy_note,
                    "action": action,
                    "retry_pressure": retry_pressure,
                    "design_validation": design_validation,
                    "health_validation": health_validation,
                    "graph_gate_pressure": graph_gate_pressure,
                    "consistency": consistency,
                    "knowledge_delivery": delivery,
                    **({"recovery_evidence": recovery} if recovery else {}),
                    **({"owner_plan": owner_plan} if owner_plan is not None else {}),
                }
            },
            next_hint=decision,
        )

    @staticmethod
    def _recovery_evidence(state, ctx, health):
        """Report the current cycle's retries independently of authorization or gate decisions."""
        from agents.harness.projection import project_task_metadata
        from agents.harness.tasks import HarnessCoordinator

        events = []
        pool = getattr(ctx, "harness_coordinator", None)
        if isinstance(pool, HarnessCoordinator):
            for record in pool.task_snapshots_for_run(state.run_id):
                if record.get("loop_index") != state.loop_count or not record.get("guardian_recovery"):
                    continue
                row = project_task_metadata(record)
                if recovery := row.get("guardian_recovery"):
                    events.append({
                        **recovery, "module_id": row["module_id"], "task_id": row["task_id"],
                        "attempts": row["native_recovery_attempts"], "completed": row.get("native_recoveries", 0),
                        "task_outcome": row.get("status"),
                    })
        if recovery := health.get("recovery"):
            events.append({
                **recovery, "module_id": "guardian", "attempts": 1,
                "completed": int(recovery["outcome"] == "completed"),
                "observed_devices": state.run_metadata["guardian_health_observation"]["devices"],
            })
        return events[-16:]

    @staticmethod
    def _safe_float(value: Any, default: float) -> float:
        try:
            return float(value)
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _vector3(value: Any, default: list[float]) -> list[float]:
        if isinstance(value, (list, tuple)) and len(value) == 3:
            out: list[float] = []
            for item in value:
                try:
                    out.append(float(item))
                except (TypeError, ValueError):
                    return list(default)
            return out
        return list(default)

    @staticmethod
    def _resolve_graph_gate_pressure(state: OrchestratorState, *, rechecking: bool = False) -> dict[str, Any]:
        """Summarize graph-wide Guardian gates emitted by all agents/stages."""
        metadata = state.run_metadata if isinstance(state.run_metadata, dict) else {}
        gates = metadata.get("guardian_gates") if isinstance(metadata.get("guardian_gates"), list) else []
        incidents = metadata.get("incident_records") if isinstance(metadata.get("incident_records"), list) else []

        from policies.guardian_condition import belongs_to_run, open_incident

        gates = [row for row in gates if belongs_to_run(state, row)]
        incidents = [row for row in incidents if belongs_to_run(state, row)]
        from copy import deepcopy
        from policies.guardian_gate_lifecycle import resolve_completed_retries, resolve_image_rechecks

        resolve_image_rechecks(gates, incidents)
        if rechecking and state.stage.value == "guardian" and state.retry_counters.get("guardian"):
            # While checking the same work, do not feed our own previous exception
            # back into the decision. Only a completed post gate retires it.
            from policies.guardian_gate_lifecycle import new_agent_attempt, software_failure
            work = new_agent_attempt(state, "", stage="guardian")["work_id"]
            gates = [row for row in gates if not (
                row.get("stage") == "guardian" and row.get("agent") == GuardianAgent.name
                and row.get("phase") == "exception" and row.get("loop_id") == state.loop_count
                and row.get("run_id") == state.run_id and row.get("experiment_id") == state.experiment_id
                and software_failure(row) and row["audit_log"]["agent_attempt"]["work_id"] == work)]
        # Retry summarization must not silently rewrite persisted audit records. The
        # runtime completion hook persists resolution; this projection also
        # handles restored checkpoints already carrying verified completion.
        if any((row.get("audit_log") or {}).get("agent_completion") for row in gates if isinstance(row, dict)):
            gates, incidents = deepcopy((gates, incidents))
            resolve_completed_retries(gates, incidents, [])
        from policies.graph_review import UNVERIFIED, notice_key, note_occurrence
        program_notices = {}
        active_gates: list[dict[str, Any]] = []
        warning_gates: list[dict[str, Any]] = []
        for index, gate in enumerate(gates):
            if not isinstance(gate, dict):
                continue
            audit = gate.get("audit_log") or {}
            if audit.get("lifecycle") == "resolved" and audit.get("resolved_by"):
                continue
            decision = str(gate.get("decision") or gate.get("status") or "").lower()
            stage = str(gate.get("stage") or "").lower()
            if stage == "guardian" and decision in {"allow", "allow_with_warning"}:
                continue
            summary = {
                "gate_id": gate.get("gate_id", ""),
                "stage": stage,
                "phase": gate.get("phase", ""),
                "decision": decision,
                "reason_code": gate.get("reason_code", ""),
                "risk_score": gate.get("risk_score", 0.0),
            }
            if decision in {"block", "safe_stop"}:
                active_gates.append(summary)
            elif index >= len(gates) - 30 and decision in {"require_human_approval", "allow_with_warning"}:
                key = notice_key(gate)
                if key is not None:
                    if key in program_notices:
                        note_occurrence(program_notices[key], gate)
                        continue
                    summary.update(reason_code=UNVERIFIED, occurrences=0, unversioned=0, program_hashes=[])
                    note_occurrence(summary, gate)
                    program_notices[key] = summary
                warning_gates.append(summary)
        active_incidents = []
        for incident in incidents:
            if not isinstance(incident, dict):
                continue
            if open_incident(incident):
                active_incidents.append({
                    "incident_id": incident.get("incident_id") or incident.get("id") or "",
                    "stage": incident.get("stage", ""),
                    "reason_code": incident.get("reason_code") or incident.get("failure_code") or "",
                    "severity": incident.get("severity", ""),
                })
        primary = active_gates[0] if active_gates else warning_gates[0] if warning_gates else active_incidents[0] if active_incidents else {}
        recommended_action = "continue"
        if any(str(item.get("decision")) == "safe_stop" for item in active_gates):
            recommended_action = "safe_stop"
        elif active_gates:
            recommended_action = "recover"
        elif warning_gates or active_incidents:
            recommended_action = "continue_with_warning"
        status = "fail" if active_gates else "warning" if warning_gates or active_incidents else "pass"
        return {
            "status": status,
            "recommended_action": recommended_action,
            "primary_reason": primary.get("reason_code", "") if isinstance(primary, dict) else "",
            "active_gate_count": len(active_gates),
            "warning_gate_count": len(warning_gates),
            "active_incident_count": len(active_incidents),
            "active_gates": active_gates[-10:],
            "warning_gates": warning_gates[-10:],
            "active_incidents": active_incidents[-10:],
        }

    def _resolve_device_health(self, state: OrchestratorState, ctx: AgentContext) -> dict[str, Any]:
        snapshot = dict(state.device_health or {})
        observed = set()
        read_failed = True
        recovery = None

        def boundary():
            return (state.run_id, state.experiment_id, state.loop_count, state.stage, state.mode,
                    state.current_experiment_spec.get("specimen_id"))

        original = boundary()

        def current():
            return (boundary() == original and not state.is_paused and not state.stop_requested
                    and not state.safe_stop_requested and not state.emergency_stop_requested
                    and not state.run_metadata.get("active_safety_sources"))

        try:
            spec = state.current_experiment_spec if isinstance(state.current_experiment_spec, dict) else {}
            printer_test_path = str(
                spec.get("printer_test_path")
                or spec.get("test_printer_path")
                or spec.get("printer_bridge_mode")
                or ""
            ).strip()
            real_test_printer = printer_test_path in {"installed_printer", "physical_print", "actual_print", "bambulab_x2d"}
            health_request = {
                "runtime_mode": "test" if real_test_printer else state.mode.value,
                "printer_test_path": printer_test_path,
                "test_printer_path": printer_test_path,
                "allow_test_printer_live": bool(spec.get("allow_test_printer_live") or real_test_printer),
                "test_printer_transport": "real"
                if real_test_printer
                else str(spec.get("test_printer_transport") or ""),
            }
            for key in ("printer_profile_id", "printer_profile", "printer_provider", "provider", "printer_model"):
                if spec.get(key):
                    health_request[key] = spec[key]
            try:
                health_payload = ctx.tools.call("device.health", dict(health_request))
            except Exception as exc:
                plan = recovery_plan("device.health", exc)
                if not plan or not current():
                    raise
                # Only the failed observation is repeatable. A reported fault
                # is evidence for normal health validation, never a retry cue.
                recovery = {**plan, "outcome": "failed"}
                health_payload = ctx.tools.call(plan["tool"], health_request)
                if not current():
                    recovery["outcome"] = "superseded"
                    health_payload = None
            if isinstance(health_payload, dict):
                from utils.hardware_alert_lifecycle import reconcile
                reconcile(state, health_payload.get('printer') or {})
                observed_devices = health_payload.get("observed_devices", health_payload)
                for key in ("printer", "camera", "robot", "utm", "simulator"):
                    if key in health_payload and key in observed_devices:
                        snapshot[key] = health_payload[key]
                        observed.add(key)
                read_failed = health_payload.get("ok") is False or not observed
        except Exception:
            read_failed = True

        unhealthy: list[str] = []
        observed_states = {}
        for device, raw_status in snapshot.items():
            if isinstance(raw_status, dict):
                status = str(raw_status.get("state") or raw_status.get("status") or "unknown").strip().lower()
                if raw_status.get("ok") is False or raw_status.get("failure_code"):
                    unhealthy.append(f"{device}:{raw_status.get('failure_code') or status}")
                    if device in observed:
                        observed_states[device] = "failed"
                    continue
            else:
                status = str(raw_status).strip().lower()
            if device in observed:
                observed_states[device] = status
            status_head = status.split(":", 1)[0]
            if status == "unknown" and device not in observed:
                # An unobserved placeholder is neither a fresh fault nor a ready device.
                continue
            if status in self._UNHEALTHY_DEVICE_STATES or status_head in self._UNHEALTHY_DEVICE_STATES:
                unhealthy.append(f"{device}:{status}")
            elif device not in observed:
                snapshot[device] = "unknown"

        active_alerts: list[dict[str, Any]] = []
        from utils.hardware_alert_lifecycle import active_alerts as current_alerts
        metadata_alerts = current_alerts(state)
        if isinstance(metadata_alerts, list):
            for alert in metadata_alerts[-10:]:
                if isinstance(alert, dict) and bool(alert.get("blocks_workflow", False)):
                    active_alerts.append(alert)
                    device = str(alert.get("device_class") or "hardware")
                    code = str(alert.get("failure_code") or alert.get("status") or "alert")
                    entry = f"{device}:{code}"
                    if entry not in unhealthy:
                        unhealthy.append(entry)
        health_status = "fail" if unhealthy else "unknown" if read_failed else "pass"
        if recovery and recovery["outcome"] != "superseded":
            recovery["outcome"] = "completed" if health_status == "pass" else "failed"
        state.run_metadata["guardian_health_observation"] = {
            **({"recovery": recovery} if recovery else {}),
            "source": "device.health", "status": health_status, "loop_id": state.loop_count,
            "observed_at": datetime.now(timezone.utc).isoformat() if observed else None,
            "devices": sorted(observed),
            "states": observed_states,
        }
        return {
            "status": health_status,
            **({"recovery": recovery} if recovery else {}),
            "snapshot": snapshot,
            "unhealthy_devices": unhealthy,
            "active_hardware_alerts": active_alerts,
        }

    @staticmethod
    def _catalog_parameters(spec: dict[str, Any], state: OrchestratorState | None) -> dict[str, Any]:
        """Check the locked handoff; STL bytes and printability belong to Specimen."""
        from agents.design.geometry_adapter import validate_constraints
        from workspaces.design.agent_inputs import MIN_FINAL_RESOLUTION
        from workspaces.design.catalog import DesignCatalog
        from workspaces.design.engine import normalize_request, request_sha256

        catalog = DesignCatalog()
        request = normalize_request(spec["geometry_request"], catalog)
        record = catalog.resolve(request["module_id"], request["geometry_id"], request["provider_version"])
        if (record["descriptor"]["agent_handoff"] is not True or request["quality"] != "final"
                or request["resolution"] < MIN_FINAL_RESOLUTION or request != spec["geometry_request"]):
            raise ValueError("Expected a final normalized agent geometry_request.")
        validate_constraints(spec["constraints"])
        fingerprint = request_sha256(request)
        if (spec.get("geometry_type") != request["geometry_id"]
                or spec.get("specimen_size_mm") != request["specimen_size_mm"]
                or spec.get("candidate_fingerprint") != fingerprint):
            raise ValueError("Geometry identity, envelope or fingerprint differs from geometry_request.")
        receipt = spec.get("geometry_receipt")
        identity = {"candidate_id": spec["candidate_id"], "specimen_id": spec["specimen_id"]}
        if state is not None:
            identity.update(run_id=state.run_id, experiment_id=state.experiment_id)
        if (not isinstance(receipt, dict) or receipt.get("schema") != "ax4lab.geometry_receipt.v1"
                or receipt.get("quality") != "final" or receipt.get("ok") is not True
                or receipt.get("final_geometry_valid") is not True or receipt["checks"].get("ok") is not True
                or receipt.get("request") != request or receipt.get("request_sha256") != fingerprint
                or receipt.get("source_fingerprint") != record["source_fingerprint"]
                or any(receipt["identity"].get(key) != value for key, value in identity.items())):
            raise ValueError("Missing, invalid or mismatched final geometry_receipt.")
        return request["parameters"]

    def _validate_design_spec(
        self,
        spec: dict[str, Any],
        recent_failures: list[FailureRecord],
        *,
        state: OrchestratorState | None = None,
    ) -> dict[str, Any]:
        reject_reasons: list[str] = []
        warnings: list[str] = []

        if not isinstance(spec, dict) or not spec:
            return {
                "status": "fail",
                "reject_reasons": ["current_experiment_spec is missing or invalid."],
                "warnings": warnings,
            }

        candidate_id = str(spec.get("candidate_id", "")).strip()
        specimen_id = str(spec.get("specimen_id", "")).strip()
        geometry_type = str(spec.get("geometry_type", "")).strip()
        constraints = spec.get("constraints") if isinstance(spec.get("constraints"), dict) else {}

        if not candidate_id:
            reject_reasons.append("candidate_id is missing.")
        if not specimen_id:
            reject_reasons.append("specimen_id is missing.")
        catalog_design = "geometry_request" in spec or "geometry_receipt" in spec
        parameters = spec
        if catalog_design:
            try:
                parameters = self._catalog_parameters(spec, state)
            except (AttributeError, KeyError, OSError, OverflowError, TypeError, ValueError) as exc:
                return {"status": "fail", "reject_reasons": [f"Invalid catalog geometry: {exc}"], "warnings": []}
        if not geometry_type:
            reject_reasons.append("geometry_type is missing.")
        if not catalog_design and geometry_type in {
            "gyroid", "lattice_bcc", "lattice_fcc", "lattice_octet",
            "honeycomb", "auxetic_reentrant", "random_voronoi",
        }:
            for field in ("wall_thickness_mm", "cell_size_mm"):
                if self._safe_float(parameters.get(field), 0.0) <= 0:
                    reject_reasons.append(f"{field} must be positive.")
        # Geometry belongs to the design owner. Check the actual experiment
        # constraints here without imposing a second set of design defaults.
        size = self._vector3(spec.get("specimen_size_mm"), [])
        for field in ("max_specimen_size_mm", "utm_fixture_limit_mm"):
            if field not in constraints:
                continue
            limits = self._vector3(constraints[field], [])
            if len(size) != 3 or len(limits) != 3:
                reject_reasons.append(f"Cannot compare specimen_size_mm with {field}.")
            elif any(actual > limit for actual, limit in zip(size, limits)):
                reject_reasons.append(f"specimen_size_mm exceeds {field}.")

        minimum = max(self._safe_float(source.get(key), 0.0) for source, key in (
            (constraints, "minimum_feature_size_mm"), (constraints, "nozzle_diameter_mm"),
            (spec, "nozzle_diameter_mm"), (constraints, "min_wall_thickness_mm"),
            (constraints, "fdm_min_wall_thickness_mm")))
        for field in ("wall_thickness_mm", "strut_diameter_mm"):
            if field in parameters and self._safe_float(parameters[field], -1.0) < minimum:
                reject_reasons.append(f"{field} below nozzle/feature minimum.")

        mass = self._safe_float(spec.get("expected_mass_g"), -1.0)
        print_time = self._safe_float(spec.get("expected_print_time_min"), -1.0)
        max_mass = self._safe_float(constraints.get("max_mass_g"), 0.0)
        max_print_time = self._safe_float(constraints.get("max_print_time_min"), 0.0)
        allow_time_over = bool(constraints.get("allow_print_time_overrun", False))
        if 0 < max_mass < mass:
            reject_reasons.append("expected_mass_g exceeds max_mass_g.")
        if 0 < max_print_time < print_time and not allow_time_over:
            reject_reasons.append("expected_print_time_min exceeds max_print_time_min.")

        require_flat = bool(constraints.get("require_flat_compression_faces", False))
        legacy_cap = bool(parameters.get("top_bottom_cap", False))
        top_cap = bool(parameters.get("top_cap_enabled", legacy_cap))
        bottom_cap = bool(parameters.get("bottom_cap_enabled", legacy_cap))
        has_skin = not catalog_design or parameters.get("skin_thickness_mm", 0) > 0
        if require_flat and not (top_cap and bottom_cap and has_skin):
            reject_reasons.append("top_cap_enabled and bottom_cap_enabled must both be true for flat compression fixtures.")

        failure_pattern = self._failure_pattern_match(
            candidate_id=candidate_id,
            specimen_id=specimen_id,
            geometry_type=geometry_type,
            recent_failures=recent_failures,
        )
        if failure_pattern:
            # Memory is historical evidence, not a current interlock. Current
            # design, device and unresolved graph gates still decide blocking.
            warnings.append(f"Historical failure reference: {failure_pattern}")

        if 0 < max_mass and max_mass * 0.9 <= mass <= max_mass:
            warnings.append("expected_mass_g is close to max_mass_g.")
        if 0 < max_print_time and max_print_time * 0.9 <= print_time <= max_print_time * 1.05:
            warnings.append("expected_print_time_min is close to max_print_time_min.")

        status = "fail" if reject_reasons else ("warning" if warnings else "pass")
        return {"status": status, "reject_reasons": reject_reasons, "warnings": warnings}

    @staticmethod
    def _failure_pattern_match(
        *,
        candidate_id: str,
        specimen_id: str,
        geometry_type: str,
        recent_failures: list[FailureRecord],
    ) -> str:
        same_geometry_high_risk = 0
        for record in recent_failures:
            context = record.context if isinstance(record.context, dict) else {}
            if candidate_id and str(context.get("candidate_id", "")).strip() == candidate_id:
                return "candidate_id matches known failure memory pattern."
            if specimen_id and str(context.get("specimen_id", "")).strip() == specimen_id:
                return "specimen_id matches known failure memory pattern."
            if geometry_type and str(context.get("geometry_type", "")).strip() == geometry_type:
                if str(record.failure_type).strip() == "guardian_design_validation":
                    same_geometry_high_risk += 1
        if same_geometry_high_risk >= 2:
            return "geometry_type repeatedly triggered high-risk failures."
        return ""

    @staticmethod
    def _consistency_check(
        *,
        spec: dict[str, Any],
        latest_analysis: dict[str, Any],
        latest_observations: dict[str, Any],
        uncertainty: float,
        retry_pressure: int,
    ) -> dict[str, Any]:
        issues: list[str] = []
        warnings: list[str] = []

        objective = GuardianAgent._safe_float(latest_analysis.get("objective_score"), -1.0)
        analysis_ok = latest_analysis.get("ok")
        analysis_failure_code = str(latest_analysis.get("failure_code") or "").strip()
        failure_tags = latest_analysis.get("failure_tags") if isinstance(latest_analysis.get("failure_tags"), list) else []
        handoff_gate = latest_analysis.get("equipment_handoff_gate") if isinstance(latest_analysis.get("equipment_handoff_gate"), dict) else {}
        trust_score = latest_analysis.get("trust_score") if isinstance(latest_analysis.get("trust_score"), dict) else {}
        trust_gate = str(trust_score.get("gate") or "").strip().lower()
        multifidelity_comparison = latest_analysis.get("multifidelity_comparison") if isinstance(latest_analysis.get("multifidelity_comparison"), dict) else {}
        anomaly = bool(latest_observations.get("anomaly", False))
        expected_proxy = GuardianAgent._safe_float(spec.get("expected_objective_proxy_score"), -1.0) if isinstance(spec, dict) else -1.0
        if isinstance(spec, dict) and spec.get("score_semantics") == "legacy_heuristic_compatibility_only":
            # Compatibility values are not measured/predicted scientific objectives.
            expected_proxy = -1.0

        if analysis_ok is False:
            issues.append(f"analysis blocked: {analysis_failure_code or 'unknown_failure'}.")
        if str(handoff_gate.get("status") or "").lower() == "blocked":
            blockers = handoff_gate.get("blockers") if isinstance(handoff_gate.get("blockers"), list) else []
            detail = str(handoff_gate.get("failure_code") or (blockers[0] if blockers else "equipment_handoff_gate"))
            issues.append(f"equipment handoff gate blocked: {detail}.")
        if trust_gate == "block":
            reasons = trust_score.get("reasons") if isinstance(trust_score.get("reasons"), list) else []
            detail = ", ".join(str(item) for item in reasons[:3]) or "trust_score"
            issues.append(f"multi-fidelity trust gate blocked BO/physical continuation: {detail}.")
        elif trust_gate == "calibrate_only":
            warnings.append("multi-fidelity trust gate requests calibration before BO/physical continuation.")
        if any(str(item).startswith(("UTM_DATA_", "EQUIPMENT_LIVE_EVIDENCE_INCOMPLETE", "UTM_SAVE_EXPORT_")) for item in failure_tags):
            warnings.append("analysis failure tags contain UTM data/evidence gate failures.")
        legacy_score = latest_analysis.get("objective_semantics") != "compiled_or_physical_observation"
        if legacy_score and objective >= 0.0 and expected_proxy >= 0.0 and objective < expected_proxy * 0.55:
            warnings.append("observed objective is far below expected proxy score.")
        if legacy_score and anomaly and objective >= 0.8:
            warnings.append("camera anomaly conflicts with high objective score.")
        if uncertainty is not None and uncertainty >= 0.3:
            warnings.append("analysis uncertainty is high.")
        if retry_pressure >= 3:
            warnings.append("retry pressure is high.")

        status = "fail" if issues else ("warning" if warnings else "pass")
        result = {"status": status, "issues": issues, "warnings": warnings}
        if trust_score:
            result["trust_score"] = trust_score
        if multifidelity_comparison:
            result["multifidelity_comparison"] = multifidelity_comparison
        return result
