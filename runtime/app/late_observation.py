"""Reconcile a late observation return through the existing ORC and Saved Runs owners."""
from copy import deepcopy
import re

from app import scene_recovery as scene, observation_history as history
from app.scene_recovery import require
from agents.core.orchestrator import error_recovery as errors
from orchestrator.state import Stage, Mode


def snapshot(c):
    """Controller.snapshot lacks the execution record attached by /api/state."""
    snap = c.snapshot()
    if "equipment_runtime" not in snap:
        from agents.equipment.agent import LabEquipmentAgent
        ctx = c._deps.agent_context
        require(ctx.paths.memory_root is not None)
        execution = LabEquipmentAgent._runtime_service(ctx).latest(run_id=snap["state"]["run_id"])
        snap["equipment_runtime"] = dict(execution=execution)
    return snap


async def _observation(record):
    from device_bridges.lerobot.saved_runs import _request
    ident = record["robot_run_id"]
    require(re.fullmatch("[0-9a-f]{32}", ident))
    terminal = await _request("GET", "/runs/" + ident, "physical")
    latest = (await _request("GET", "/runs", "physical"))["runs"]
    proof = history.proof_for(terminal)
    if record["receipt"].get("retry_of"):
        require(terminal.get("retry_of") == record["receipt"]["retry_of"] and
                proof != terminal.get("observation_return_proof"))
    else:
        require("retry_of" not in terminal and "retry_approval" not in terminal and "observation_retry_proof" not in terminal)
    require(latest and latest[0]["id"] == ident == terminal["id"]
            and terminal["execution_target"] == "physical" and terminal["status"] == "FAILED"
            and terminal.get("finished_at") and re.fullmatch("[0-9a-f]{64}", proof or "")
            and not set(terminal).intersection({"pickup_execution", "attachment", "measurements",
                "measurement_error", "utm_placement", "empty_return_review",
                "platen_return_review", "scene_retry_eligible"}))
    scene.verify_receipt(record, terminal)
    return proof


async def checkpoint(deps, run_id, read):
    """Read twice around ORC inference. Leave the original terminal receipt unchanged."""
    root = deps.run_root
    run = scene.run_directory(root, run_id, exact_child=True)
    folder = run / "recovery"

    snap, plan = await read()
    raw = snap["state"]
    meta = raw["run_metadata"]
    require(raw["run_id"] == run_id and raw["stage"] == Stage.GUARDIAN.value
            and raw["mode"] == Mode.LIVE.value and raw["is_paused"] is True
            and (not meta.get("return_review_wait") if not meta.get("scene_retry") else
                 (meta.get("return_review_wait") or {}).get("status") == "consumed"))
    record = meta["mtc_execution"]
    name = history.stem(record["robot_run_id"], meta.get("scene_retry"))

    def unused():
        require(not folder.is_symlink() and not (folder / (name+".json")).exists()
                and not (folder / (name+".claim")).exists()
                and not any(not path.with_suffix(".claim").exists() for path in folder.glob("return_review*.json")))
    unused()
    proof = await _observation(record)
    state, row = scene.boundary(deepcopy(snap), plan, root, run_id, returned=True, observation=proof)
    m = state.run_metadata
    active = scene.observation_gate(state)
    gate, = [g for g in m["guardian_gates"] if g["gate_id"] == active["gate_id"]]
    previous = m["latest_error_review"]
    require(previous["status"] == "reviewed" and previous["owner"] == "orchestrator_agent"
            and previous["action"] == "reconcile" and previous["tool"] == "route_failure"
            and previous["call_id"] and previous in m["error_reviews"] and not previous.get("capability"))
    scene.verify_evidence(state, gate, previous)
    files = [scene.digest(p) for p in scene.paths(run, plan)]
    # Capability discovery sees the new console proof only in a detached view.
    if m.get("scene_retry"):
        # scene.boundary verified every earlier one-use claim and failed empty return.
        cap = dict(operation="reobserve", source=record["robot_run_id"], proof=proof,
                   effect="observed, rejected before grasp, empty return", owner="vision_agent")
    else:
        view = state.model_copy(deep=True)
        view.run_metadata["mtc_execution"]["receipt"]["observation_return_proof"] = proof
        cap = errors.capability(view, errors.evidence(view, gate))
    require(cap and cap["source"] == record["robot_run_id"] and cap["proof"] == proof)
    registry = deps.agent_registry
    owner = registry.get(deps.orchestrator_agent_name)
    review = await owner.review_failure(deps.agent_context, state, gate, attestation=cap, registry=registry)
    require(review == m["latest_error_review"] and review in m["error_reviews"] and review["capability"] == cap)
    if review.get("status") != "reviewed" or review.get("action") != "reobserve":
        raise ValueError("ORC did not select reobservation")
    scene.verify_proposal(state, review)
    require(await _observation(record) == proof)
    current, session = await read()
    unused()
    require(current["state"] == raw and session["planning_session_id"] == plan["planning_session_id"]
            and session["transcript_path"] == plan["transcript_path"]
            and files == [scene.digest(p) for p in scene.paths(run, session)])
    # Save only the verified state and execution status, not ancillary HTTP telemetry.
    updated = deepcopy(raw)
    for key in ("latest_error_review", "error_reviews"):
        updated["run_metadata"][key] = deepcopy(m[key])
    doc = dict(state=updated, is_running=current["is_running"], equipment_runtime=current["equipment_runtime"])
    if "runtime" in current:
        doc["runtime"] = current["runtime"]
    scene.save(doc, session, root, run_id, review=review)
    saved, admitted, _ = scene.load(root, run_id, returned=True)
    require(admitted["id"] == row["id"] and admitted["review"] == review)
    return saved, admitted


async def attach(c, run_id):
    """Attach the held checkpoint only. A retry still goes through scene_recovery.retry."""
    from app.workcell_release import cell_for
    state = c._state

    async def read():
        scene.inactive(c)
        require(c._state is state and state.run_id == run_id and run_id not in cell_for(c).closures())
        return snapshot(c), c.planning_snapshot()

    saved, row = await checkpoint(c._deps, run_id, read)
    for key in ("latest_error_review", "error_reviews"):
        state.run_metadata[key] = deepcopy(saved.run_metadata[key])
    scene.attach_review(state, row, returned=True)
    pending = state.run_metadata["return_review_wait"]["placement"]
    return dict(ok=True, status="review_required", run_id=run_id, placement_id=pending["placement_id"],
                robot_run_id=state.run_metadata["mtc_execution"]["robot_run_id"], actuation_performed=False)
