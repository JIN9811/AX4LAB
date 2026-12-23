"""Read-only projection of visits on the admitted graph.

A visit describes work an owner may perform. It neither sets a routing hint nor
admits a tool. In particular, expected verification is not evidence of success.
"""
from __future__ import annotations

from copy import deepcopy

from orchestrator.cycle_progress import is_final_review, planned_cycles
from orchestrator.state import Mode
from utils.utm_clear_cycle import current_clear, matches


def _supplied_at_handoff(state):
    """Before Design, the current planning handoff owns the specimen source."""
    boundary = state.run_metadata.get("orchestrator_planning_boundary")
    if not isinstance(boundary, dict) or not boundary.get("task_id"):
        return False
    constraints = boundary.get("constraints")
    return (state.mode == Mode.LIVE and state.loop_count == 0
            and boundary.get("key") == f"{state.run_id}:planning-design:{boundary['task_id']}"
            and boundary.get("experiment_id") == state.experiment_id
            and boundary.get("goal") == state.active_goal
            and isinstance(constraints, dict) and constraints.get("existing_specimen") is True)


def experiment(state):
    spec, metadata = state.current_experiment_spec or {}, state.run_metadata
    contract = metadata.get("orchestrator_design_contract") or {}
    if contract.get("run_id", state.run_id) != state.run_id:
        contract = {}
    supplied = spec.get("existing_specimen") is True or contract.get("phase") == "existing_specimen"
    if not contract and not spec:
        supplied = _supplied_at_handoff(state)
    queue = metadata.get("specimen_pipeline") or {}
    accepted = queue.get("completed", state.loop_count)
    return {
        "specimen_source": "existing" if supplied else "design",
        "optimization": (contract.get("optimization") or {}).get("status", "unspecified"),
        "planned_cycles": planned_cycles(state),
        "accepted_cycles": accepted,
        "specimen_id": spec.get("specimen_id", ""),
        "mass_source": "cas_scale" if spec.get("cas_scale") else "",
    }


def module_step(node, module):
    """Retain owner and output declarations, not model configuration or credentials."""
    module = module or {}
    handler = str(module.get("handler") or node.handler or "").strip()
    outputs = []
    for field in [module.get("output_contracts"), (module.get("io_contract") or {}).get("output")]:
        if isinstance(field, list):
            outputs.extend(str(item).strip() for item in field if str(item).strip())
    result = {"stage": node.stage, "label": node.label or node.stage,
              "module_id": node.module_id or "", "handler": handler,
              "agent": handler.removeprefix("agent.") if handler.startswith("agent.") else handler.replace(".", "_")}
    if outputs:
        result["required_outputs"] = list(dict.fromkeys(outputs))
    return result


def stage_definitions(graph, modules_by_node):
    return {node.stage: module_step(node, modules_by_node.get(node.id))
            for node in graph.nodes if node.stage and graph.node_for_stage(node.stage) == node.id}


def _phase(state, stage):
    if current_clear(state):
        return "clear"
    verifications = state.run_metadata.get("utm_verifications") or {}
    if matches(state, verifications) and (verifications.get("verification_1") or {}).get("confirmed"):
        return "placed"
    if stage == "vision":
        execution = state.run_metadata.get("manipulation_execution") or {}
        if matches(state, execution) and execution.get("success") is True:
            return "placed"
        saved = state.run_metadata.get("orchestrator_incoming_handoff") or {}
        record = (state.run_metadata.get("orchestrator_checkpoints") or {}).get(saved.get("key")) or {}
        if (saved.get("run_id") == state.run_id and saved.get("loop") == state.loop_count
                and saved.get("stage") == stage and record.get("status") == "consumed"
                and (record.get("payload") or {}).get("stage") == "manipulation"):
            return "placed"
    return "pickup"


def purpose(state, stage, phase=None):
    spec = state.current_experiment_spec or {}
    phase = phase or _phase(state, stage)
    if stage == "specimen":
        return "prepare_existing" if experiment(state)["specimen_source"] == "existing" else "fabrication"
    if stage == "vision":
        return {"clear": "clearance_verification", "placed": "placement_verification"}.get(phase, "pickup_observation")
    if stage == "manipulation":
        return "removal" if phase == "clear" else "transfer"
    if stage == "equipment" and spec.get("test_type") == "compression":
        return "compression"
    if stage == "bo":
        from experiments.specimen_queue import outstanding_observations
        if is_final_review(state):
            return "final_report"
        contract = state.run_metadata.get("orchestrator_design_contract") or {}
        if contract.get("phase") == "catalog_request":
            from agents.bo.catalog_search import review_task
            return review_task(state, contract)
        return "awaiting_observations" if outstanding_observations(state) else "propose_design"
    return stage


def remaining_visits(state, graph, definitions, *, start=None):
    """Trace a single cycle, projecting only branches the graph actually offers."""
    stage = (start or state.stage).value
    if stage == "idle":
        stage = graph.next_stage("idle", state_metadata=state.run_metadata)
    phase = _phase(state, stage)
    spec = state.current_experiment_spec or {}
    transfer = spec.get("workcell_transfer_review") or spec.get("mtc_task")
    removal = spec.get("removal") or current_clear(state)
    route, visited = [], set()
    while stage in definitions and stage not in ("complete", "error") and (stage, phase) not in visited:
        visited.add((stage, phase))
        task = purpose(state, stage, phase)
        route.append({**deepcopy(definitions[stage]), "purpose": task})
        if stage == "guardian":
            break
        # Resolve conditional visits using a local forecast only. A stale
        # requested_next_stage from an earlier owner must not affect this view.
        forecast = {}
        if stage == "vision" and phase == "pickup" and transfer:
            forecast = {"requested_next_stage": "manipulation"}
        elif stage == "equipment" and removal:
            forecast = {"utm_clear_next_stage": "manipulation"}
        elif stage == "vision" and phase == "clear":
            forecast = {"utm_clear_next_stage": "analysis"}
        successor = graph.configured_next_stage(stage, state_metadata=forecast)
        if stage == "equipment" and successor in ("manipulation", "vision"):
            phase = "clear"
        elif stage == "manipulation" and phase == "pickup":
            phase = "placed"
        stage = successor
    return route


def work_items(state, steps):
    """Equipment and artifacts still in this route, in actual visit order."""
    physical, artifacts = [], []
    spec = state.current_experiment_spec or {}
    supplied = experiment(state)["specimen_source"] == "existing"
    live = state.mode == Mode.LIVE
    for step in steps:
        stage, task = step["stage"], step["purpose"]
        if stage == "design":
            artifacts.append("design_spec.json")
        elif stage == "specimen":
            if supplied:
                artifacts.append("specimen_result")
                if live:
                    physical.append("printer.lower_bed")
            else:
                artifacts.extend(["specimen.stl", "specimen.gcode"])
                if live:
                    physical.append("printer.start_or_virtual_bridge")
                if spec.get("allow_ejection") is True:
                    physical.append("printer.auto_ejection_if_enabled")
        elif stage == "vision":
            artifacts.append("vision_frames_or_signals")
            if supplied and task == "pickup_observation":
                if live:
                    physical.append("robot.observe_pickup")
                continue
            physical.append({"placement_verification": "vision.verify_placement",
                             "clearance_verification": "vision.verify_clearance"}.get(
                                 task, "vision.verify_print_or_fixture_state"))
        elif stage == "manipulation":
            artifacts.append("robot_task_result.json")
            if live and task == "removal":
                physical.append("robot.utm_to_discard")
            elif live and spec.get("cas_scale"):
                physical.extend(["scale.zero", "robot.pick_to_scale", "scale.measure", "robot.scale_to_utm"])
            elif live:
                physical.append("robot.pick_to_utm")
        elif stage == "equipment":
            artifacts.append("utm_raw_file")
            if live:
                physical.append("equipment.utm_start_test")
        elif stage == "analysis":
            artifacts.append("analysis_bo_handoff.json")
        elif stage == "knowledge":
            artifacts.append("knowledge_memory_record.json")
        elif stage == "bo":
            catalog = (state.run_metadata.get("orchestrator_design_contract") or {}).get("phase") == "catalog_request"
            artifacts.append("bo_decision.json" if catalog or task in {"final_report", "awaiting_observations", "scheduled_design"} else "bo_trace.json")
        elif stage == "guardian":
            artifacts.append("guardian_events.jsonl")
    return physical, list(dict.fromkeys(artifacts))
