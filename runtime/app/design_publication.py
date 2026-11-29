"""Complete a suspended Live Design handoff using its approved owner attempt."""
from __future__ import annotations

import json

from orchestrator.approval_binding import fingerprint
from orchestrator.state import Stage
from utils.vision_cycle_runtime import cycle_receipt_path, verified_cycle_receipt
from workspaces.design.agent_inputs import resolve_agent_inputs
from workspaces.design.engine import request_sha256
from workspaces.design.profile_reference import profile_reference

CURSOR = "pending_design_publication"


def remember(state, constraints):
    gate_key = state.run_metadata["approval_blocked_stage"]["gate_key"]
    gate = state.run_metadata["runtime_approvals"][gate_key]
    binding = gate["binding"]
    if "planning_design" in binding:
        state.run_metadata[CURSOR] = {
            "gate_key": gate_key, "approval_id": gate["approval_id"], "binding_sha256": fingerprint(binding),
            "constraint_keys": sorted(constraints), "constraints_sha256": fingerprint(constraints),
        }


def approved_gate(controller, loop, cursor):
    state = controller._state
    gate = state.run_metadata["runtime_approvals"][cursor["gate_key"]]
    binding = gate["binding"]
    if (state is not loop._state or state.stop_requested or state.safe_stop_requested or state.emergency_stop_requested
            or state.run_metadata.get("active_safety_sources") or gate["source"] != "module_gate"
            or gate["status"] != "approved" or gate["approval_id"] != cursor["approval_id"]
            or gate["agent"] != loop._agent_name_for_stage(Stage.DESIGN)
            or fingerprint(binding) != cursor["binding_sha256"]):
        raise ValueError("Design publication has no current execution approval")
    if state.stage == Stage.DESIGN and gate.get("published_design"):
        raise ValueError("The approved Design already published its result")
    current = loop.approval_binding(Stage.DESIGN)
    # Only the specimen input is replaced by the completed Design result.
    if state.stage == Stage.SPECIMEN:
        current["specimen_digest"] = binding["specimen_digest"]
    if current != binding or not loop.vision_preparation_is_current(binding["vision_preparation"]):
        raise ValueError("Approved Design route, cycle or setup changed")
    selected = binding["planning_design"]
    profile = profile_reference(selected)
    active = resolve_agent_inputs(profile, memory_root=controller._paths.memory_root, require_saved_final=True)
    if request_sha256(active["geometry_request"]) != selected["request_sha256"]:
        raise ValueError("Approved Workspace geometry changed")
    return gate


def publish(controller, loop, cursor, *, recover_local=False):
    from policies.guardian_gate import gate_blocks_execution, guardian_gate

    state = controller._state
    gate = approved_gate(controller, loop, cursor)
    binding = gate["binding"]
    selected, vision = binding["planning_design"], binding["vision_preparation"]
    root = controller._deps.run_root / state.run_id
    verified = verified_cycle_receipt(cycle_receipt_path(root, selected["cycle"]), gate["approval_id"], vision)
    payload = state.run_metadata["design_agent_payload"]
    guardian = payload["guardian_gate"]
    current_guardian = guardian_gate(state=state, stage="design", phase="pre", agent=gate["agent"],
                                    payload={"module_runtime": loop._module_runtime_payload(Stage.DESIGN)})
    if current_guardian["decision"] not in {"allow", "allow_with_warning"}:
        raise ValueError("Current Guardian policy holds Design publication")
    if (state.stage != Stage.SPECIMEN or (state.is_paused and not recover_local) or gate_blocks_execution(guardian)
            or guardian.get("decision") not in {"allow", "allow_with_warning"}
            or state.agent_status[gate["agent"]].success is not True
            or payload["design_decision"]["status"] != "accepted"):
        raise ValueError("Design has no authorized successful handoff")
    execution = payload["artifact_execution"]
    attempt = execution["attempt_index"]
    if type(attempt) is not int or attempt < 1:
        raise ValueError("Invalid Design attempt")
    directory = root / "runtime" / "loops" / f"loop-{state.loop_count + 1:06}" / gate["agent"] / f"attempt-{attempt:06}"
    manifest = json.loads((directory / "manifest.json").read_bytes())
    if (execution["manifest_path"] != str((directory / "manifest.json").relative_to(root))
            or manifest["execution_id"] != execution["execution_id"] or manifest["status"] != "completed"
            or manifest["agent"] != gate["agent"] or manifest["attempt_index"] != attempt
            or (manifest["run_id"], manifest["experiment_id"], manifest["stage"], manifest["loop_index"]) !=
               (state.run_id, state.experiment_id, "design", state.loop_count)):
        raise ValueError("Completed Design attempt belongs to a different execution")
    owner_input = json.loads((directory / "input.json").read_bytes())["state"]
    original = owner_input["current_experiment_spec"]
    old_gate = owner_input["run_metadata"]["runtime_approvals"][cursor["gate_key"]]
    if (old_gate["approval_id"] != gate["approval_id"] or old_gate.get("status") != "approved"
            or old_gate["binding"] != binding or fingerprint(original) != binding["specimen_digest"]):
        raise ValueError("Design attempt did not consume the approved input")
    constraints = {key: original["constraints"][key] for key in cursor["constraint_keys"]}
    if fingerprint(constraints) != cursor["constraints_sha256"]:
        raise ValueError("Design planning constraints changed")
    from orchestrator.langgraph_runtime import compact_runtime_payload
    owner_result = json.loads((directory / "result.json").read_bytes())
    base = state.current_experiment_spec
    if owner_result["status"] != "completed" or compact_runtime_payload(owner_result["data"]["experiment_spec"]) != base:
        raise ValueError("Current Design output differs from the successful owner result")
    receipt = base["geometry_receipt"]
    if (profile_reference(receipt["identity"]) != profile_reference(selected)
            or receipt["request_sha256"] != selected["request_sha256"]
            or not any(a.get("key") == "result.stl_path" and a.get("status") == "copied" and
                       a.get("sha256") == receipt["artifacts"]["stl"]["sha256"] for a in manifest["artifacts"])):
        raise ValueError("Final geometry does not match the approved owner attempt")
    spec = controller._planning_design_spec(base, constraints, selected["cycle"])
    seal = {"approval_id": gate["approval_id"], "binding_sha256": cursor["binding_sha256"],
                  "execution_id": execution["execution_id"], "cycle": selected["cycle"],
                  "vision_receipt_sha256": fingerprint(verified), "vision_request": vision}
    controller._write_planning_artifacts(spec, publication=seal)
    gate["published_design"] = {"specimen": spec["specimen_id"], "sha256": fingerprint(seal),
                                "approval_id": gate["approval_id"], "binding_sha256": cursor["binding_sha256"]}
    state.current_experiment_spec = spec


def required_publication(state, specimen):
    """Join a live handoff to its approved owner; older unsealed publications remain readable."""
    if CURSOR in state.run_metadata and (state.current_experiment_spec or {}).get("specimen_id") == specimen:
        raise ValueError("Design publication has not been acknowledged")
    records = state.run_metadata.get("runtime_approvals", {})
    matches = [(g, g["published_design"]) for g in records.values() if isinstance(g, dict)
               and isinstance(g.get("published_design"), dict) and g["published_design"].get("specimen") == specimen]
    if not matches:
        return None
    if len(matches) != 1:
        raise ValueError("Ambiguous Design publication")
    gate, acknowledgement = matches[0]
    if (gate["status"] != "approved" or gate["approval_id"] != acknowledgement["approval_id"]
            or fingerprint(gate["binding"]) != acknowledgement["binding_sha256"]):
        raise ValueError("The publication no longer has its matching approval")
    return acknowledgement["sha256"]


async def resume_publication(controller):
    """Resume only the approved owner or its local publication, never the next stage."""
    state = controller._state
    cursor = state.run_metadata[CURSOR]
    blocked = {"ok": False, "status": "blocked", "run_id": state.run_id}
    lock = controller._planning_request_lock
    if lock.locked():
        return {**blocked, "message": "Planning already has an active request."}
    async with lock:
        loop = controller._new_execution_run_loop(interval_seconds=0, on_event=controller._broadcast_event)
        if (state.stage == Stage.DESIGN and state.is_paused
                or any(g.get("status") == "pending" and g.get("source") in {"module_gate", "guardian_gate"}
                       for g in state.run_metadata.get("runtime_approvals", {}).values())):
            return {**blocked, "message": "Resolve the outstanding execution decision first."}
        if state.stage == Stage.DESIGN:
            rejection = await controller._plc_service_start_rejection()
            if rejection:
                return rejection
        if (controller._state is not state or state.run_metadata.get(CURSOR) is not cursor
                or controller._active_safety_sources() or controller._planning_handoff_active()
                or (controller._run_task and not controller._run_task.done())
                or state.stop_requested or state.safe_stop_requested or state.emergency_stop_requested):
            return {**blocked, "message": "The active run or its safety state changed."}
        if state.stage == Stage.DESIGN:
            if state.is_paused:
                return {**blocked, "message": "Design is paused."}
            await loop.step()
        elif state.stage == Stage.SPECIMEN and cursor.get("local_hold"):
            await controller._resume_design_publication(loop, recover_local=True)
        elif state.stage == Stage.SPECIMEN and not state.is_paused:
            await controller._resume_design_publication(loop)
        if CURSOR in state.run_metadata:
            return {**blocked, "message": "The approved handoff still requires review."}
        return {"ok": True, "status": "design_published", "run_id": state.run_id}
