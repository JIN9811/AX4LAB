"""Derive cycle limits, inputs and handoff contracts."""

from __future__ import annotations

import json
from typing import Any
from copy import deepcopy
from agents.bo.agent import BOAgent
from orchestrator.state import Mode, Stage
from app.planning_display import PLANNING_RESUME_CONTEXT_KEY


class CycleContracts:
    @classmethod
    def _is_planning_test_cycle(cls, payload: dict[str, Any]) -> bool:
        # During initial Design, the spec's test policy is still nested. Limit
        # this normalization to cycle accounting, not device execution policy.
        nested = payload.get("constraints") if isinstance(payload.get("constraints"), dict) else {}
        return cls._is_planning_test_spec({**nested, **payload})

    def _bound_series_limit(self, payload: dict[str, Any]) -> int | None:
        from orchestrator.cycle_progress import planned_cycles
        mode = "test" if self._is_planning_test_cycle(payload) else self._state.mode.value
        contract = self._state.run_metadata.get("planning_cycle_contract") or {}
        return planned_cycles(self._state) if contract.get("mode") == mode else None

    def _planning_cycle_limit(self, payload: dict[str, Any]) -> int:
        """Use a reviewed live schedule during recovery. Drafts still use their own inputs."""
        if not self._is_planning_test_cycle(payload) and self._state.mode == Mode.LIVE:
            return self._bound_series_limit(payload) or 1
        return self._requested_cycle_limit(payload)

    def _requested_cycle_limit(self, payload: dict[str, Any]) -> int:
        from utils.test_mode_execution_profiles import validate_total_cycles
        from orchestrator.settings_setup import run_settings, run_target
        target = run_target(self._state, "test_mode")
        if not self._is_planning_test_cycle(payload) and not (target and self._state.mode == Mode.TEST):
            return 1
        if target:
            # This one shared limit is independent of device profile selection.
            return validate_total_cycles(run_settings(self._state, "test_mode", target)["total_cycles"])
        nested = payload.get("constraints") if isinstance(payload.get("constraints"), dict) else {}
        raw_profile = payload.get("test_mode_profile", nested.get("test_mode_profile"))
        profile = raw_profile if isinstance(raw_profile, dict) else {}
        count = payload.get("test_total_cycles", nested.get("test_total_cycles", profile.get("total_cycles", self.TEST_MODE_LOOP_CYCLES)))
        return validate_total_cycles(count)

    def _bind_planning_cycle_contract(self, payload: dict[str, Any]) -> int:
        """Publish the resolved loop budget as the only GUI cycle denominator."""
        total_cycles = self._requested_cycle_limit(payload)
        is_test_plan = self._is_planning_test_cycle(payload)
        if not is_test_plan and self._state.mode == Mode.LIVE:
            from app.workcell_review import run_inputs
            total_cycles = run_inputs(self).get("schedule", {}).get("limit", total_cycles)
        mode = "test" if is_test_plan else self._state.mode.value
        return self._record_cycle_budget(total_cycles, mode=mode, source="planning_runtime")

    def _bind_direct_test_cycles(self) -> dict | None:
        """Pin the operator's shared count. No profile or equipment permissions are selected."""
        from orchestrator.cycle_progress import planned_cycles
        from utils.test_mode_execution_profiles import TestModeExecutionProfileStore

        if (self._state.mode != Mode.TEST or self._active_graph_id != "atr_closed_loop"
                or planned_cycles(self._state) is not None):
            return None
        settings = TestModeExecutionProfileStore(self._test_mode_execution_profiles_path).snapshot()
        if rejection := self._test_profile_rejection(settings):
            return rejection
        self._record_cycle_budget(settings["total_cycles"], mode="test", source="test_mode_settings")
        return None

    @staticmethod
    def _test_profile_rejection(settings: dict) -> dict | None:
        if any(w.get("code") == "PROFILE_STORE_INVALID" for w in settings.get("warnings", [])):
            return {"ok": False, "status": "blocked", "failure_code": "PROFILE_STORE_INVALID",
                    "message": "The saved Test Mode profile could not be read. Review Test Mode settings."}
        return None

    def _new_series_rejection(self) -> dict | None:
        """An inactive task can still own an interrupted series or an initial review."""
        state = self._state
        boundary = state.run_metadata.get("orchestrator_planning_boundary") or {}
        if (state.is_paused or boundary.get("status") == "deferred"
                or (state.stage not in {Stage.IDLE, Stage.COMPLETE}
                    and state.run_metadata.get(PLANNING_RESUME_CONTEXT_KEY))):
            return {"ok": False, "status": "blocked", "failure_code": "RUN_RECOVERY_PENDING",
                    "message": "Resume or reset the current experiment before starting a new run."}
        return None

    def _record_cycle_budget(self, total_cycles: int, *, mode: str, source: str) -> int:
        self._state.run_metadata["planning_cycle_contract"] = {
            "schema": "planning_cycle_contract.v1",
            "mode": mode,
            "total_cycles": int(total_cycles),
            "source": source,
        }
        safety_budget = self._state.run_metadata.get("safety_budget")
        safety_budget = dict(safety_budget) if isinstance(safety_budget, dict) else {}
        safety_budget["max_loop_count"] = int(total_cycles)
        self._state.run_metadata["safety_budget"] = safety_budget
        return total_cycles

    def _reset_planning_workflow_controls(self) -> None:
        """Clear stale operator-control flags before a newly requested Live GUI workflow."""
        self._cancel_operator_teleop_handoffs(reason="new_workflow_reset")
        self._state.safe_stop_requested = False
        self._state.stop_requested = False
        self._state.emergency_stop_requested = False
        self._state.is_paused = False
        self._state.run_metadata.pop(PLANNING_RESUME_CONTEXT_KEY, None)
        self._state.run_metadata["_planning_workflow_controls_reset"] = True

    def _clear_previous_specimen_tail_state(self, specimen_id: str) -> None:
        """Discard control signals from a different specimen before a new tail starts.

        The last camera artifacts intentionally remain visible until the next
        capture updates them. They are evidence only and must not drive routing.
        """
        metadata = self._state.run_metadata
        previous = metadata.get("specimen_result") if isinstance(metadata.get("specimen_result"), dict) else {}
        previous_specimen_id = str(previous.get("specimen_id") or "").strip()
        current_specimen_id = str(specimen_id or "").strip()
        if not previous_specimen_id or not current_specimen_id or previous_specimen_id == current_specimen_id:
            return

        for key in (
            "latest_vision_observation",
            "vision_agent_payload",
            "vision_handoff_packet",
            "vision_decision_register",
            "vision_metrics",
            "vision_report",
            "latest_vision_agent_report",
            "vision_signal",
            "vision_operator_intervention",
            "manipulation_agent_payload",
            "manipulation_handoff_packet",
            "manipulation_decision_register",
            "manipulation_metrics",
            "manipulation_report",
            "latest_manipulation_agent_report",
            "manipulation_result",
            "robot_task_result",
            "mtc_execution", "mtc_clear_execution", "transfer_tare", "transfer_mass",
            "fixture_release", "utm_verifications", "utm_clear_execution", "utm_clear_requirement",
            # A completed clearance routes Vision directly to Analysis. This
            # signal and its input CSV belong only to that specimen.
            "utm_clear_next_stage", "utm_data_ready", "initial_manipulation_execution",
            "manipulation_execution", "manipulation_task_progress", "manipulation_vision_admission",
            "manipulation_robot_task_result", "manipulation_manipulation_report", "vision_vision_report",
            "equipment_agent_payload", "equipment_handoff_packet", "equipment_decision_register",
            "equipment_metrics", "equipment_result", "equipment_report", "equipment_handoff",
        ):
            metadata.pop(key, None)
        self._state.latest_observations = {}

    def _design_constraints_for_cycle(self, base_constraints: dict[str, Any]) -> dict[str, Any]:
        """Merge BO recommendation into DesignAgent constraints for the next cycle."""
        if base_constraints.get("existing_specimen") is True:
            return deepcopy(base_constraints)
        constraints = dict(base_constraints)
        contract = self._state.run_metadata.get("orchestrator_design_contract") or {}
        if "geometry_request" in contract:
            request = deepcopy(contract["geometry_request"])
            constraints.update(geometry_request=request, geometry_type=request["geometry_id"],
                               specimen_size_mm=deepcopy(request["specimen_size_mm"]))
            return constraints
        bo_update = self._state.run_metadata.get("bo_recommended_constraints")
        if isinstance(bo_update, dict):
            for key, value in bo_update.items():
                if key != "boundary_cleanup" and value not in (None, "", []):
                    constraints[key] = value
            geometry = self._normalize_planning_geometry_type(
                bo_update.get("geometry_type") or bo_update.get("preferred_geometry_type")
            )
            if geometry:
                constraints["geometry_type"] = geometry
                constraints["preferred_geometry_type"] = geometry
        contract = self._state.run_metadata.get("orchestrator_design_contract")
        requested = contract.get("requested_parameters") if isinstance(contract, dict) else {}
        if isinstance(requested, dict):
            for key in ("cell_size_mm", "wall_thickness_mm"):
                if requested.get(key) not in (None, "", []):
                    constraints[key] = requested[key]
        geometry = self._normalize_planning_geometry_type(
            constraints.get("geometry_type") or constraints.get("preferred_geometry_type")
        )
        if geometry == "gyroid":
            from utils.gyroid_contract import validate_candidate
            if surface := (contract or {}).get("fixed_surface"):
                constraints.update(surface, top_bottom_cap=surface["top_cap_enabled"] or surface["bottom_cap_enabled"])
            validate_candidate(constraints)
        return constraints

    def _publish_orchestrator_design_contract(
        self,
        base_constraints: dict[str, Any],
        *,
        cycle_index: int,
        total_cycles: int,
    ) -> dict[str, Any]:
        """Publish the only authoritative active-variable request consumed by DesignAgent."""
        constraints = dict(base_constraints)
        from orchestrator.setup_design_space import approved_bo_space, apply_reviewed_bounds, validate_setup_point
        from utils.gyroid_contract import parameter_space, validate_candidate, validate_manufacturing_point
        from workspaces.design.agent_inputs import resolve_agent_inputs
        approved, binding = approved_bo_space(self._state, self._planning_session_id, self._setup_store,
                                              memory_root=self._paths.memory_root)
        previous = self._state.run_metadata.get("orchestrator_design_contract") or {}
        planning = self._state.run_metadata.get("orchestrator_planning_boundary") or {}
        series_binding = {}
        if "specimen_series" in constraints:
            from orchestrator.settings_setup import run_target
            from workspaces.design.series import select
            if approved or run_target(self._state, "design.profile"):
                raise ValueError("A reviewed series conflicts with a single design profile or BO Setup.")
            constraints, series_binding = select(constraints, self._paths.memory_root, cycle_index, total_cycles)
        if constraints.get("existing_specimen") is True:
            if approved or cycle_index != 1 or total_cycles != 1 or "bo_setup_binding" in constraints:
                raise ValueError("A supplied specimen cannot be optimized or repeated")
            # Generate a catalog reference, not a fabrication recipe. The reviewed
            # outer dimensions define the CAD envelope, not any device's limits.
            from agents.design.agent import DesignAgent
            geometry = DesignAgent.reference_design(constraints, self._paths.memory_root)
            self._state.run_metadata["orchestrator_design_contract"] = {
                **geometry, "geometry_role": "reference_only",
                "schema":"orchestrator_design_contract.v1", "run_id":self._state.run_id,
                "contract_id":f"design-{self._state.run_id}-c001", "phase":"existing_specimen",
                "producer_agent":"orchestrator_agent", "consumer_agent":"design_agent",
                "cycle_index":1, "total_cycles":1, "status":"ready",
                "specimen_size_mm":deepcopy(constraints["specimen_size_mm"]),
                "optimization":{"status":"not_requested"}}
            return constraints
        for record in (constraints, previous, planning):
            if "bo_setup_binding" in record and record["bo_setup_binding"] != binding:
                raise ValueError("BO candidate belongs to a different Setup revision")
        if approved:
            from workspaces.design.setup_domain import is_catalog_domain
            if is_catalog_domain(approved):
                from agents.bo.catalog_search import publish
                return publish(self._state, constraints, self._paths.memory_root,
                               approved, binding, cycle_index, total_cycles)
            apply_reviewed_bounds(constraints, approved)
        from agents.design.agent import DesignAgent
        constraints = DesignAgent.reviewed_inputs(self._state, constraints, self._paths.memory_root)
        geometry = resolve_agent_inputs(constraints, memory_root=self._paths.memory_root)
        if geometry is not None:
            if approved:
                raise ValueError("Catalog request cannot consume an approved gyroid BO Setup")
            request = geometry["geometry_request"]
            self._state.run_metadata["orchestrator_design_contract"] = {
                **geometry, **series_binding, "schema": "orchestrator_design_contract.v1", "run_id": self._state.run_id,
                "contract_id": f"design-{self._state.run_id}-c{int(cycle_index):03d}",
                "producer_agent": "orchestrator_agent", "consumer_agent": "design_agent",
                "cycle_index": int(cycle_index), "total_cycles": int(total_cycles),
                "phase": "catalog_request", "source": "design_workspace_input_contract", "status": "ready",
                "optimization": {"status": "not_requested", "scope": "fixed_catalog_geometry"}}
            constraints.pop("design_profile_id", None)
            constraints.pop("design_profile_revision", None)
            constraints.update(geometry_request=deepcopy(request), geometry_type=request["geometry_id"],
                               specimen_size_mm=deepcopy(request["specimen_size_mm"]))
            return constraints
        is_test = self._is_planning_test_spec(constraints)
        if is_test and not approved:
            constraints.setdefault("cell_size_bounds_mm", [5.0, 10.0])
            constraints.setdefault("wall_thickness_bounds_mm", [0.6, 1.2])
        if is_test and not approved:
            # The closed-loop design artifact must contain only the TPMS body.
            # Compression platens belong to CAE, not to the generated STL.
            constraints.update(
                {
                    "top_cap_enabled": False,
                    "bottom_cap_enabled": False,
                    "top_bottom_cap": False,
                    "skin_thickness_mm": 0.0,
                    "require_flat_compression_faces": False,
                    "test_loop_surface_caps_disabled": True,
                }
            )
        surface = {}
        if not approved and any(key in constraints for key in
                                ("bottom_cap_enabled", "top_cap_enabled", "top_bottom_cap", "skin_thickness_mm")):
            top = constraints.get("top_cap_enabled", False)
            bottom = constraints.get("bottom_cap_enabled", constraints.get("top_bottom_cap", True))
            skin = constraints.get("skin_thickness_mm", .8)
            import math
            if (type(top) is not bool or type(bottom) is not bool or type(skin) not in (int, float)
                    or not math.isfinite(skin) or skin < 0):
                raise ValueError("Invalid surface controls in the experiment plan")
            surface = {"top_cap_enabled": top, "bottom_cap_enabled": bottom,
                       "skin_thickness_mm": max(.2, float(skin or .8)) if top or bottom else 0.}
            constraints.update(surface, top_bottom_cap=top or bottom)
        next_request = self._state.run_metadata.get("next_design_request")
        next_request = next_request if isinstance(next_request, dict) else {}
        next_parameters = next_request.get("constraints") if isinstance(next_request.get("constraints"), dict) else {}
        bo_settings = self._state.run_metadata.get("bo_settings")
        bo_settings = bo_settings if isinstance(bo_settings, dict) else {}
        agreed_space = approved or parameter_space(constraints)
        if agreed_space and not approved:
            agreed_space = parameter_space(constraints, required=True)
            bo_settings = {**bo_settings, "parameter_space": agreed_space}
            self._state.run_metadata["bo_settings"] = dict(bo_settings)
        normalized_bo_settings, _warnings = BOAgent.normalize_settings(bo_settings)
        request_parameter_space = dict(normalized_bo_settings["parameter_space"])
        next_parameter_space = next_request.get("parameter_space")
        if not agreed_space and isinstance(next_parameter_space, dict) and next_parameter_space:
            canonical_space = BOAgent._two_variable_parameter_space(next_parameter_space)
            request_parameter_space = {
                key: value for key, value in canonical_space.items() if key in next_parameter_space
            }

        initial_request: dict[str, Any] = {}
        optimization = constraints.get("design_optimization") if isinstance(constraints.get("design_optimization"), dict) else {}
        initial_design = optimization.get("initial_design") if isinstance(optimization.get("initial_design"), dict) else {}
        uses_lhs = bool(agreed_space) or is_test or initial_design.get("sampler") == "latin_hypercube"
        initial_seed = initial_design.get("seed", normalized_bo_settings["random_seed"])
        initial_size = initial_design.get("size", normalized_bo_settings["initial_design_size"])
        if uses_lhs:
            if type(initial_seed) is not int or not 0 <= initial_seed < 2**32:
                raise ValueError("The initial sampler seed must be an unsigned 32-bit integer")
            # Publish the sampling settings to the BO owner too. Its later LHS
            # prefix must be identical even when the explicit seed is zero.
            bo_settings = {**bo_settings, "random_seed": initial_seed, "initial_design_size": initial_size}
            self._state.run_metadata["bo_settings"] = bo_settings
        pipeline = self._state.run_metadata.get("specimen_pipeline") or {}
        initializing = bool(pipeline and not pipeline.get("completed"))
        from learning.bo_parameter_space import BOParameterSpace
        replicate = bool(approved and pipeline and 1 < cycle_index <= pipeline["limit"]
                         and not BOParameterSpace.from_mapping(approved).active_dimensions)
        if approved and cycle_index > 1 and not next_parameters and not initializing and not replicate:
            raise ValueError("Approved BO Setup requires an accepted next candidate for this design cycle")
        if replicate:
            requested = BOParameterSpace.from_mapping(approved).decode([])
            request_parameter_space = approved
            phase, source = "fixed_replicate", "approved_fixed_setup"
        elif uses_lhs and (cycle_index <= 1 or not next_parameters or initializing):
            initial_request = BOAgent.initial_design_request(
                self._state,
                seed=initial_seed,
                initial_design_size=initial_size,
                approved_space=approved, incoming=constraints,
            )
            requested = initial_request.get("constraints") if isinstance(initial_request.get("constraints"), dict) else {}
            request_parameter_space = (
                dict(initial_request["parameter_space"])
                if isinstance(initial_request.get("parameter_space"), dict)
                else {}
            )
            phase = str(initial_request.get("phase") or "initial_design")
            if phase == "initial_design":
                source = "test_mode_deterministic_lhs" if is_test else "bo_agent_initial_design_request"
            else:
                source = "test_mode_acquisition_ready" if is_test else "bo_agent_acquisition_ready"
        elif uses_lhs:
            requested = dict(next_parameters)
            bo_result = self._state.run_metadata.get("bo_agent")
            bo_result = bo_result if isinstance(bo_result, dict) else {}
            phase = str(bo_result.get("optimization_phase") or "acquisition")
            source = "bo_agent_next_design_request"
        else:
            requested = {
                key: constraints.get(key)
                for key in ("cell_size_mm", "wall_thickness_mm")
                if constraints.get(key) not in (None, "", [])
            }
            phase = "orchestrator_defined"
            source = "orchestrator_json"

        if approved:
            candidate_scope = initial_request or next_request
            if not replicate and (candidate_scope.get("parameter_space") != approved
                    or (not initial_request and (next_request.get("status") != "ready"
                        or next_request.get("run_id") != self._state.run_id
                        or next_request.get("experiment_id") != self._state.experiment_id))):
                raise ValueError("BO candidate domain or run differs from approved Setup")
            validate_setup_point(requested, approved)
            if initial_request:
                selected = [point for point in initial_request.get("points", []) if point.get("status") == "next"]
                if (len(selected) != 1 or selected[0].get("index") != initial_request.get("index")
                        or selected[0].get("parameters") != requested):
                    raise ValueError("BO candidate differs from the selected initial design point")
            validate_manufacturing_point(requested["cell_size_mm"], requested["wall_thickness_mm"], constraints)
            if "bo_setup_binding" in constraints and previous.get("cycle_index") == cycle_index:
                if any(constraints.get(key) != value for key, value in requested.items()):
                    raise ValueError("Resumed Design candidate differs from its approved BO request")
        active = {
            key: requested[key]
            for key in ("cell_size_mm", "wall_thickness_mm")
            if requested.get(key) not in (None, "", [])
        }
        if approved:
            active = dict(requested)
            constraints["bo_setup_binding"] = binding
        if agreed_space:
            request_parameter_space = agreed_space
        validate_candidate({**constraints, **active}, request_parameter_space)
        contract: dict[str, Any] = {
            "schema": "orchestrator_design_contract.v1",
            "contract_id": f"design-{self._state.run_id}-c{int(cycle_index):03d}",
            "producer_agent": "orchestrator_agent",
            "consumer_agent": "design_agent",
            "mode": "test" if is_test else self._state.mode.value,
            "phase": phase,
            "cycle_index": int(cycle_index),
            "total_cycles": int(total_cycles),
            "source": source,
            "requested_parameters": active,
            "manufacturing_constraints": {"minimum_actual_wall_mm": max(0.4, float(constraints.get("fdm_min_wall_thickness_mm", 0.4))),
                "inspection": "actual_mesh_before_slice", "on_failure": "reject_without_changing_design_variables"},
            "optimization": constraints.get("design_optimization")
            if isinstance(constraints.get("design_optimization"), dict)
            else {},
            "status": "ready" if {"cell_size_mm", "wall_thickness_mm"} <= active.keys() else "blocked",
        }
        if surface:
            contract["fixed_surface"] = surface
        if approved:
            contract["bo_setup_binding"] = binding
        if request_parameter_space:
            contract["parameter_space"] = request_parameter_space
        if initial_request:
            contract["initial_design"] = {
                "sampler": initial_request.get("sampler"),
                "index": initial_request.get("index"),
                "target": initial_request.get("target"),
                "seed": initial_request.get("seed"),
                "normalization": initial_request.get("normalization"),
                "points": [
                    dict(point)
                    for point in initial_request.get("points", [])
                    if isinstance(point, dict)
                ],
            }
            self._state.run_metadata["bo_initial_design"] = dict(initial_request)
        elif uses_lhs and phase == "initial_design":
            bo_result = self._state.run_metadata.get("bo_agent")
            bo_result = bo_result if isinstance(bo_result, dict) else {}
            bo_initial = bo_result.get("initial_design") if isinstance(bo_result.get("initial_design"), dict) else {}
            # Initial-design reports publish the remaining LHS points separately
            # from the posterior view, which is empty until acquisition.
            visualization = bo_result.get("lhs_visualization")
            if not isinstance(visualization, dict) or not visualization.get("initial_design"):
                visualization = bo_result.get("visualization") if isinstance(bo_result.get("visualization"), dict) else {}
            visual_initial = (
                visualization.get("initial_design")
                if isinstance(visualization.get("initial_design"), dict)
                else {}
            )
            optimization = constraints.get("design_optimization") if isinstance(constraints.get("design_optimization"), dict) else {}
            configured_initial = optimization.get("initial_design") if isinstance(optimization.get("initial_design"), dict) else {}
            contract["initial_design"] = {
                "sampler": bo_initial.get("sampler") or visual_initial.get("sampler") or "latin_hypercube",
                "index": bo_initial.get("next_index"),
                "next_index": bo_initial.get("next_index"),
                "completed": bo_initial.get("completed", visual_initial.get("completed")),
                "target": bo_initial.get(
                    "target",
                    visual_initial.get(
                        "target",
                        configured_initial.get("size", BOAgent.defaults()["initial_design_size"]),
                    ),
                ),
                "seed": initial_seed,
                "normalization": "unit_hypercube",
                "points": [
                    dict(point)
                    for point in visual_initial.get("points", [])
                    if isinstance(point, dict)
                ],
            }

        self._state.run_metadata["orchestrator_design_contract"] = contract
        if active:
            # Keep the legacy projection synchronized for existing GUI/report consumers.
            self._state.run_metadata["bo_recommended_constraints"] = dict(active)
            constraints.update(active)
        return constraints

    def _seed_initial_bo_design_constraints(
        self,
        base_constraints: dict[str, Any],
        *,
        total_cycles: int,
    ) -> dict[str, Any]:
        """Seed only multi-cycle test workflows with the first unobserved LHS design."""
        constraints = dict(base_constraints)
        from workspaces.design.agent_inputs import is_catalog_input
        # A reviewed catalog profile is resolved once by the Design handoff.
        # Pre-publishing it here would drop the profile revision before admission.
        if ("specimen_series" in constraints or is_catalog_input(constraints)
                or total_cycles <= 1 or not self._is_planning_test_spec(constraints)):
            return constraints
        return self._publish_orchestrator_design_contract(
            constraints,
            cycle_index=1,
            total_cycles=total_cycles,
        )

    @classmethod
    def _closed_loop_static_design_constraints(cls, constraints: dict[str, Any]) -> dict[str, Any]:
        """Keep operator/static settings while freeing shape variables for BO/design updates."""
        from workspaces.design.agent_inputs import is_catalog_input
        if "specimen_series" in constraints or is_catalog_input(constraints):
            return deepcopy(constraints)

        def clean_mapping(source: dict[str, Any]) -> dict[str, Any]:
            cleaned: dict[str, Any] = {}
            for key, value in source.items():
                if key in cls.CLOSED_LOOP_FREE_SHAPE_KEYS:
                    continue
                if key == "constraints":
                    continue
                cleaned[key] = value
            nested = source.get("constraints")
            if isinstance(nested, dict):
                nested_clean = {
                    key: value
                    for key, value in nested.items()
                    if key not in cls.CLOSED_LOOP_FREE_SHAPE_KEYS and key != "constraints"
                }
                if nested_clean:
                    cleaned["constraints"] = nested_clean
            return cleaned

        return clean_mapping(constraints if isinstance(constraints, dict) else {})

    @staticmethod
    def _design_reference_spec(previous_spec: dict[str, Any] | None, next_spec: dict[str, Any]) -> dict[str, Any]:
        """Return a previous-shape reference so each test cycle can display two shapes."""
        if isinstance(previous_spec, dict) and previous_spec.get("specimen_id"):
            return dict(previous_spec)
        if "geometry_request" in next_spec:
            return deepcopy(next_spec)
        reference = dict(next_spec)
        candidate_id = str(next_spec.get("candidate_id", "candidate"))
        reference["candidate_id"] = f"baseline-before-{candidate_id}"
        reference["specimen_id"] = f"specimen-baseline-before-{candidate_id}"
        reference["generation_strategy"] = "baseline_reference_before_first_test_cycle"
        return reference

    def _artifact_pair_payload(
        self,
        *,
        previous_spec: dict[str, Any] | None,
        next_spec: dict[str, Any],
        next_artifacts: dict[str, str],
    ) -> dict[str, Any]:
        previous_display = self._design_reference_spec(previous_spec, next_spec)
        previous_artifacts = self._write_planning_artifacts(previous_display)
        return {
            "previous": {
                "label": "Previous shape",
                "experiment_spec": previous_display,
                "artifacts": previous_artifacts,
            },
            "next": {
                "label": "Next shape",
                "experiment_spec": next_spec,
                "artifacts": next_artifacts,
            },
        }

    def _format_design_cycle_message(
        self,
        *,
        experiment_spec: dict[str, Any],
        previous_spec: dict[str, Any] | None,
        cycle_index: int,
        total_cycles: int,
    ) -> str:
        if experiment_spec.get("existing_specimen") is True:
            return (f"Design Agent · {experiment_spec['geometry_type']} · {experiment_spec['specimen_size_mm']} mm"
                    " · Existing specimen · reviewed dimensions, no printing")
        bo_update = self._state.run_metadata.get("bo_recommended_constraints")
        if isinstance(experiment_spec.get("geometry_request"), dict):
            request = experiment_spec["geometry_request"]
            return (f"Design Agent · cycle {cycle_index}/{total_cycles}\n"
                    f"{request['geometry_id']} · {request['representation']} · "
                    f"{request['specimen_size_mm']} mm\n"
                    + json.dumps(request["parameters"], ensure_ascii=False))
        bo_note = json.dumps(bo_update, ensure_ascii=False) if isinstance(bo_update, dict) and bo_update else "n/a"
        if cycle_index <= 1:
            return (
                f"Design Agent가 cycle {cycle_index}/{total_cycles} 첫 후보 시편 설계를 생성했습니다.\n\n"
                "생성된 형상:\n"
                f"- specimen_id: {experiment_spec['specimen_id']}\n"
                f"- geometry_type: {experiment_spec['geometry_type']}\n"
                f"- specimen_size_mm: {experiment_spec['specimen_size_mm']}\n"
                f"- cell_size_mm: {experiment_spec['cell_size_mm']}\n"
                f"- wall_thickness_mm: {experiment_spec['wall_thickness_mm']}\n"
                f"- relative_density: {experiment_spec['relative_density']}\n"
                f"- expected_mass_g: {experiment_spec['expected_mass_g']}\n"
                f"- expected_print_time_min: {experiment_spec['expected_print_time_min']}\n"
                f"- BO recommendation applied: {bo_note}"
            )

        previous_display = self._design_reference_spec(previous_spec, experiment_spec)
        return (
            f"Design Agent가 cycle {cycle_index}/{total_cycles} 후보 시편 설계를 생성했습니다.\n\n"
            "이전 형상:\n"
            f"- specimen_id: {self._runtime_value(previous_display.get('specimen_id'))}\n"
            f"- geometry_type: {self._runtime_value(previous_display.get('geometry_type'))}\n"
            f"- cell_size_mm: {self._runtime_value(previous_display.get('cell_size_mm'))}\n"
            f"- wall_thickness_mm: {self._runtime_value(previous_display.get('wall_thickness_mm'))}\n\n"
            "다음 형상:\n"
            f"- specimen_id: {experiment_spec['specimen_id']}\n"
            f"- geometry_type: {experiment_spec['geometry_type']}\n"
            f"- specimen_size_mm: {experiment_spec['specimen_size_mm']}\n"
            f"- cell_size_mm: {experiment_spec['cell_size_mm']}\n"
            f"- wall_thickness_mm: {experiment_spec['wall_thickness_mm']}\n"
            f"- relative_density: {experiment_spec['relative_density']}\n"
            f"- expected_mass_g: {experiment_spec['expected_mass_g']}\n"
            f"- expected_print_time_min: {experiment_spec['expected_print_time_min']}\n"
            f"- BO recommendation applied: {bo_note}"
        )
