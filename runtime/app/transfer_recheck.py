"""Recheck a reviewed transfer at the Vision → Equipment boundary, without device I/O."""
import asyncio
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import re
import sqlite3

from agents.core.guardian.agent import GuardianAgent
from agents.equipment.qm100t_cycle import planned_trial
from agents.manipulation.decision import _digest
from agents.manipulation.saved_task import placement_context
from agents.manipulation.startup_retry import _scope
from app import scene_recovery, observation_history
from app.run_recovery import run_directory
from device_bridges.lerobot.saved_runs import observation_retry_matches
from experiments import transfer_mass
from experiments.workcell import Workcell, _identity
from orchestrator.result_evidence import _archived, checksum
from orchestrator.state import Mode, OrchestratorState, Stage
from policies.guardian_gate import guardian_gate
from utils.utm_clear_cycle import matches


def require(check, message):
    if not check:
        raise ValueError(message)


def _original(state, run, review):
    m, spec = state.run_metadata, state.current_experiment_spec
    history = review.get("observation_history", [])
    name = observation_history.stem(review["source"], history)
    packet = run / "recovery" / (name + ".json")
    ticket = packet.with_suffix(".claim")
    require(packet.resolve() == packet and ticket.resolve() == ticket, "Replaced review path")
    envelope = json.loads(packet.read_bytes())
    claim = json.loads(ticket.read_bytes())
    doc = envelope["document"]
    old = OrchestratorState.model_validate(doc["snapshot"]["state"])
    before, proposal = old.run_metadata, doc["review"]
    scene_recovery.verify_proposal(old, proposal)
    if history or before.get("scene_retry"):
        require(history and history == claim["observation_history"] == observation_history.verified(run, old)
                and all(next(g for g in before["guardian_gates"] if g["gate_id"] == item["failed_gate_id"])
                        in m["guardian_gates"] for item in history), "Earlier observation or gate changed")
    proof, checks = review["observation_return_proof"], claim["checks"]
    placement = m["vision_operator_intervention"]
    if "vision_operator_intervention" in before:
        require(review["approval"] != before["vision_operator_intervention"]["placement_id"]
                and "prior_pickup" not in claim, "Original placement review changed")
    else:
        require("prior_placement" not in claim and claim.get("prior_pickup") == scene_recovery.staged_source(old),
                "Original staged pickup changed")
    require(doc["schema"] == "return_review.v1" and _digest(doc) == envelope["digest"]
            and re.fullmatch("[0-9a-f]{64}", proof)
            and proof == doc["observation_return_proof"] == proposal["capability"]["proof"]
            and proposal["call_id"] == review["recovery_call_id"]
            and proposal["evidence"]["gate_id"] == review["failed_gate_id"]
            and claim["status"] == "confirmed" and claim["operator_confirmed"] is True
            and all(review[k] == value for k, value in claim.items() if k != "status")
            and all(checks[k] is True for k in ("empty_return_confirmed", "specimen_placed",
                                               "empty_pan", "clear_platen", "hands_clear"))
            and checks["robot_run_id"] == review["source"] and checks["placement_id"] == review["approval"]
            and review["approval"] == placement["placement_id"] and placement["status"] == "resolved"
            and placement["hands_clear"] is True and placement["specimen_placed"] is True,
            "Observation proof or operator review changed")
    expected = dict(old.current_experiment_spec, cas_scale=review["scale"])
    if checks.get("removal_confirmed") is True:
        from experiments import removal
        require(removal.authorized(state) and before["rs_preparation"] == m["rs_preparation"],
                "Recheck the original disposal task")
        expected["removal_review"] = spec["removal_review"]
    require(old.run_id == state.run_id and old.experiment_id == state.experiment_id
            and old.loop_count == state.loop_count and old.stage == Stage.GUARDIAN and old.is_paused
            and old.current_experiment_spec["cas_scale"] == review["prior_scale"]
            and all(review["prior_scale"][k] == review["scale"][k] for k in ("profile_id", "revision"))
            and expected == spec
            and before["mtc_execution"] == review["prior_execution"]
            and before["manipulation_result"]["session_id"] == review["session"]
            and before["guardian_recovery_wait"] == m["guardian_recovery_wait"],
            "The reviewed experiment or source execution changed")
    gate, = [g for g in m["guardian_gates"] if g["gate_id"] == review["failed_gate_id"]]
    require(gate in before["guardian_gates"] and gate["run_id"] == state.run_id
            and gate["experiment_id"] == state.experiment_id and gate["loop_id"] == state.loop_count,
            "Missing original Guardian hold")
    scene_recovery.verify_gate(gate, before["mtc_execution"]["receipt"]["error"])
    return gate


def _steps(state, run, memory, review):
    owner, _ = _identity(state)
    rows = [r for line in (run / "workcell.jsonl").read_text().splitlines()
            if line.strip() and (r := json.loads(line))["operation"] in ("transfer", "measure", "remove")
            and matches(state, r)]
    failed = [*review.get("observation_history", []), review]
    ids = [r["step"] for r in failed] + [review["replacement_step"]]
    require(len(set(ids)) == len(ids) and [r["id"] for r in rows] == [i for i in ids for _ in range(2)]
            and [r["status"] for r in rows] == ["running", "unknown"]*len(failed) + ["running", "completed"]
            and all(r["operation"] == "transfer" and r["resources"] == review["resources"] for r in rows),
            "Unmatched physical transfer history")
    with closing(sqlite3.connect(Workcell(memory).path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        held = sorted(r[0] for r in db.execute("SELECT resource FROM cell_owners WHERE owner=?", (owner,)))
        steps = list(db.execute("SELECT id,session,status,operation,ended IS NOT NULL FROM cell_steps "
                                "WHERE owner=? ORDER BY rowid", (owner,)))
    require(held and held == review["resources"] and steps ==
            [(r["step"], r["session"], "superseded", "transfer", 1) for r in failed] +
            [(ids[-1], review["retry_session"], "completed", "transfer", 1)],
        "The workcell owner or execution changed")


def _receipts(state, run, memory, review, man, vis):
    m = state.run_metadata
    prior, record = review["prior_execution"], m["mtc_execution"]
    receipt, original = record["receipt"], prior["receipt"]
    approval, session = review["approval"], review["retry_session"]
    action, reported = m["manipulation_result"], man["manipulation"]
    require(prior["status"] == original["status"] == "FAILED"
            and prior["robot_run_id"] == original["id"] == review["source"]
            and observation_retry_matches(receipt, review, original["xml_sha256"])
            and receipt["id"] == record["robot_run_id"] and session == review["session"] + "-" + approval
            and prior["research"] == record["research"] and prior["mtc_task"] == record["mtc_task"]
            and receipt["execution_target"] == "physical" and record["dry_run"] is False
            and placement_context(state, session) and action["handoff_status"] == "ready_for_equipment"
            and action["completion_status"] == "verified_complete" and action["rollout_stop"]["ok"] is True
            and action["rollout_stop"]["status"] == "STOPPED" and action["rollout_stop"]["session_id"] == session
            and reported["observation"]["vision_signal"]["placement_id"] == approval
            and all(reported[k] == action[k] for k in ("session_id", "robot_run_id", "status",
                                                        "ok", "utm_placement", "mtc_task")),
            "No matching completed pickup and transfer")
    mass = transfer_mass.require(state, memory)
    require(mass["scale"] == review["scale"] and mass["tare"] == m["transfer_tare"]
            and transfer_mass.tare_offset_g(mass["tare"]) == mass.get("tare_offset_g", 0.)
            and mass["tare"][0]["received_at"] >= datetime.fromisoformat(review["confirmed_at"]).timestamp(),
            "Missing a fresh zero and the measured mass")
    first = m["utm_verifications"]["verification_1"]
    evidence, artifact = first["evidence"], first["artifact"]
    observation = vis["observation"]
    image = Path(artifact["path"])
    require(matches(state, evidence) and matches(state, artifact)
            and all(evidence[k] == observation["vision_manipulation_completion"][k] for k in
                    ("run_id", "specimen_id", "loop_id", "session_id", "rollout_stopped", "detected", "post_place_interlock"))
            and first["confirmed"] is True and first["status"] == "confirmed"
            and evidence["rollout_stopped"] is True and not evidence.get("blocking_reason")
            and not evidence.get("virtualized") and evidence["detected"] is True
            and evidence["session_id"] == session == artifact["session_id"]
            and evidence["post_place_interlock"]["robot_run_id"] == record["robot_run_id"]
            and artifact["detected"] is True and artifact == vis["utm_completion_artifact_update"]
            and artifact["observation_id"] == observation["observation_id"] and not observation["anomaly"]
            and datetime.fromisoformat(artifact["captured_at"]) >= datetime.fromisoformat(receipt["finished_at"])
            and image.is_relative_to(run / "vision"), "Missing current placement evidence")
    require(man["requested_next_stage"] == "vision" and vis["requested_next_stage"] == "equipment"
            and all(d["status"] == "accepted" and d["scope_valid"] is True and d["llm_used"] is True
                    and d["run_id"] == state.run_id and d["loop_id"] == state.loop_count
                    for d in (man["manipulation_decision"], vis["vision_decision"], vis["manipulation_result_decision"])),
            "Owner reviews did not accept this transfer")
    return dict(robot_run_id=record["robot_run_id"], mass=mass["sha256"], image=checksum(image))


def verify(state, run_root, memory):
    m, spec = state.run_metadata, state.current_experiment_spec
    review, wait = m["scene_retry"], m["guardian_recovery_wait"]
    run = run_directory(run_root, state.run_id, exact_child=True)
    scene_recovery.idle(state)
    require(state.mode == Mode.LIVE and state.stage == Stage.EQUIPMENT and not state.is_paused
            and not any(m.get(k) for k in ("active_safety_sources", "equipment_result", "utm_clear_execution",
                                           "equipment_explicit_restart", "equipment_workflow_execution_id"))
            and review["status"] == "submitted" and review["scope"] == _scope(state)
            and spec["equipment_agentic_confirm_execute"] is True
            and planned_trial(state, spec, spec["qm100t_trial"]) == spec["qm100t_trial"]
            and matches(state, wait) and wait["action"] == "recover" and wait["status"] == "waiting",
            "Not the reviewed transfer boundary")
    failed = _original(state, run, review)
    pressure = GuardianAgent._resolve_graph_gate_pressure(state)
    expected = _failed_gates(m, review)
    require(pressure["active_gate_count"] == len(expected) and not pressure["active_incident_count"]
            and [g["gate_id"] for g in pressure["active_gates"]] == [g["gate_id"] for g in expected]
            and pressure["active_gates"] == wait["graph_gate_pressure"]["active_gates"],
            "Another Guardian condition is active")
    _steps(state, run, memory, review)
    man, vis = (_archived(state, run, stage) for stage in ("manipulation", "vision"))
    proof = _receipts(state, run, memory, review, man, vis)
    passed = [g for g in m["guardian_gates"] if g["phase"] == "post"][-2:]
    for stage, data, gate in zip(("manipulation", "vision"), (man, vis), passed, strict=True):
        attempt = gate["audit_log"]["agent_attempt"]
        require(gate["stage"] == stage and gate["run_id"] == state.run_id
                and gate["experiment_id"] == state.experiment_id and gate["loop_id"] == state.loop_count
                and gate["gate_id"] == m[stage + "_agent_payload"]["guardian_gate"]["gate_id"]
                and gate["created_at"] > failed["created_at"] and gate["ok_for_next_stage"] is True
                and gate["decision"] in ("allow", "allow_with_warning")
                and attempt["specimen_id"] == spec["specimen_id"]
                and attempt["task_id"] == (spec["mtc_task"]["task_id"] if stage == "manipulation" else "utm_placement"),
                "Missing approved " + stage + " post-gate")
        new = guardian_gate(state=state, stage=stage, phase="post", agent=gate["agent"], payload=data)
        require(new["decision"] in ("allow", "allow_with_warning") and new["ok_for_next_stage"] is True,
                "Guardian blocked " + stage + " review")
        proof[stage] = gate["gate_id"]
    proof.update(source=review["source"], failed=failed["gate_id"], approval=review["approval"])
    resolution = dict(resolved_by=proof["vision"], resolved_at=new["created_at"],
                      resolution="reviewed_transfer_and_placement", resolution_evidence=proof)
    for gate in expected:
        gate["audit_log"].update(lifecycle="resolved", **resolution)
    pressure = GuardianAgent._resolve_graph_gate_pressure(state)
    require(pressure["status"] != "fail" and not pressure["active_gate_count"]
            and not pressure["active_incident_count"], "Guardian pressure remains")
    return resolution


def _failed_gates(meta, review):
    matched = []
    for source in [*review.get("observation_history", []), review]:
        gate, = [g for g in meta["guardian_gates"] if g["gate_id"] == source["failed_gate_id"]]
        matched.append(gate)
    return matched


async def before_equipment(controller):
    """Commit only the reviewed hold, after checking an unchanged copy off the event loop."""
    state = controller._state
    m = state.run_metadata
    review = m.get("scene_retry") or {}
    receipt = (m.get("mtc_execution") or {}).get("receipt") or {}
    if not ("observation_return_proof" in review or "failed_gate_id" in review
            or ("retry_of" in receipt and "observation_return_proof" in receipt)):
        return
    scene_recovery.idle(state)
    require(review["scope"] == _scope(state) and not controller._active_safety_sources(),
            "The transfer scope or stop state changed")
    gates = _failed_gates(m, review)
    gate = gates[-1]
    if review.get("status") == "verified":
        resolution = gate["audit_log"]
        require(all(g["audit_log"].get("lifecycle")=="resolved" and
                    g["audit_log"].get("resolution_evidence")==resolution.get("resolution_evidence") for g in gates)
                and resolution.get("resolved_by")
                and observation_retry_matches(receipt, review, review["prior_execution"]["receipt"]["xml_sha256"])
                and resolution["resolution_evidence"]["robot_run_id"] == m["mtc_execution"]["robot_run_id"]
                and resolution["resolution_evidence"]["approval"] == review["approval"],
                "This transfer is not verified")
        return
    require(review.get("status") == "submitted", "The transfer is incomplete")
    frozen = state.model_copy(deep=True)
    resolution = await asyncio.to_thread(verify, frozen.model_copy(deep=True), controller._deps.run_root,
                                         controller._deps.agent_context.paths.memory_root)
    require(controller._state is state and state == frozen and m.get("scene_retry") is review
            and not controller._active_safety_sources(), "State changed during transfer review")
    for gate in gates:
        gate["audit_log"].update(lifecycle="resolved", **resolution)
    m["guardian_recovery_wait"].update(status="resolved", **resolution)
    review.update(status="verified", resolution=resolution)
