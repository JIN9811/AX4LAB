"""Recover a QM handoff stopped before its first saved disposal task.

The earlier blocked handoff remains in the audit record. Re-evaluate the actual
Equipment completion using the standard merger. A separate, verified
observation return can retry with the identical task and a new session.
"""
import asyncio
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
import stat

from app import compression_recovery as cr
from app import qm_result_review as rr
from app.compression_recovery import (read, require, run_directory, claim_recovery, idle, inactive,
                                      OrchestratorState, Stage, Mode)
from app.resume_routing import _guardian_resume_hold
from device_bridges.lerobot import saved_runs
from experiments import removal
from utils.utm_clear_cycle import (scope, current_clear, matches, TASK_ID, merge_utm_clear_cycle,
                                   motion_verified, clearance_missing)


def _review_expired(state):
    item = state.run_metadata.get("workcell") or {}
    return (state.stage == Stage.ERROR and state.mode == Mode.LIVE and state.is_paused
            and matches(state, item) and item.get("mode") == "live"
            and item.get("operation") == item.get("stage") == "manipulation"
            and item.get("status") == "held" and item.get("reason") == "RS_CLEARANCE_TASK_REQUIRED")


def _completed(state, snapshot, plan, run, memory, doc):
    """Validate the ordinary, successful Equipment result without re-running that owner."""
    from app import qm_receipts, platen_return
    from orchestrator.result_evidence import _measurement
    from orchestrator.handoff_boundary import authorization_scope
    m, spec = state.run_metadata, state.current_experiment_spec
    task = spec["removal"]
    identity = m["rs_preparation"]["removal_review"]["identity"]
    require((doc is None or _check_task(doc, task) == identity["task_sha256"])
            and state.agent_status["manipulation_agent"].last_result == "RS_CLEARANCE_TASK_REQUIRED"
            and m["orchestrator_observation_task"]["authorization"] == authorization_scope(state)
            and not m.get("qm_result_review") and not m.get("specimen_pipeline")
            and not m.get("platen_retry") and not m.get("equipment_explicit_restart")
            and not removal.authorized(state), "not a held removal review")
    platen_return.original_task_hash(state, task, identity)
    trial = spec["qm100t_trial"]
    require(cr.planned_trial(state, spec, trial) == trial and spec["equipment_agentic_confirm_execute"] is True,
            "trial scope changed")
    accepted = _measurement(state, run)
    wf = accepted["workflow"]
    held, ticket = qm_receipts.completed_measurement(state, run, memory, wf)
    attempt = qm_receipts.attempt_for(run, state, ticket)
    data = m["equipment_agent_payload"]
    last = snapshot["equipment_runtime"]["execution"]
    rt = memory / "equipment_runtime"
    owner = qm_receipts.EquipmentRuntimeService(rt / "workflow_decisions").get(wf)
    require(rr._accepted(memory, accepted) and owner["identity"]["experiment_id"] == state.experiment_id
            and last == qm_receipts.EquipmentRuntimeService(rt).latest(run_id=state.run_id)
            and data["equipment_skill_flow_execution"] == read(rt / "equipment_skill_flow_latest" /
                                                                (trial["profile_id"] + ".json"))
            and all(data[k] == owner["workflow_result"]["data"][k] for k in (
                "equipment_result", "utm_data_ready", "equipment_handoff", "next_specimen_readiness",
                "handoff_eligibility", "raw_data_export", "equipment_skill_flow_execution")),
            "changed device completion or review")
    verified = qm_receipts.receipts(state, memory, attempt, wf, data["equipment_skill_flow_execution"],
                                    data["raw_data_export"], last)
    pressure = cr.GuardianAgent._resolve_graph_gate_pressure(state)
    gates = m["guardian_gates"][-2:]
    require(pressure["status"] != "fail" and not pressure["active_gate_count"] and not pressure["active_incident_count"]
            and [(g["stage"], g["phase"]) for g in gates] == [("equipment", "post"), ("manipulation", "pre")]
            and all(g["run_id"] == state.run_id and g["experiment_id"] == state.experiment_id
                    and g["loop_id"] == state.loop_count and g["decision"] == "allow" and g["reason_code"] == "OK"
                    for g in gates) and not any(rr.qc.is_active(a) for a in m.get("hardware_alerts", [])),
            "unresolved equipment or Guardian hold")
    _handoff(state, data)
    files = [*cr.paths(run, plan), *(attempt / name for name in ("manifest.json", "result.json", "events.jsonl"))]
    return state, dict(**scope(state), **accepted, native_review=True, removal_identity=identity, resources=held,
                       mass=cr.transfer_mass.require(state, memory)["sha256"], receipts=cr._digest(verified),
                       session_id=current_clear(state)["session_id"], task=task, task_sha256=identity["task_sha256"],
                       transfer_id=m["mtc_execution"]["robot_run_id"], files=[cr.digest(f) for f in files],
                       owner_hash=cr._digest(owner))


def _handoff(state, result):
    """Project only a previously unissued, missing-input handoff on a private copy."""
    old = current_clear(state)
    m = state.run_metadata
    if _review_expired(state):
        require(old.get("session_id") and old.get("state") == "requested" and m.get("utm_clear_next_stage") == "manipulation"
                and not m.get("mtc_clear_execution") and not m.get("fixture_release")
                and not any(r.get("task_id") == TASK_ID or r.get("session_id") == old["session_id"]
                            for r in m.get("manipulation_skill_attempts", {}).values()),
                "removal already attempted or unavailable")
        projected = state.model_copy(deep=True)
        projected.run_metadata.pop("utm_clear_execution")
        merge_utm_clear_cycle(projected, Stage.EQUIPMENT, deepcopy(result))
        require(current_clear(projected) == old and projected.run_metadata["utm_clear_next_stage"] == "manipulation",
                "changed removal eligibility")
        projected.stage = Stage.MANIPULATION
        return projected
    review = m.get("qm_result_review") or {}
    if old.get("state") == "requested" and review.get("prior_clearance"):
        source = state.model_copy(deep=True)
        prior = source.run_metadata["qm_result_review"].pop("prior_clearance")
        source.run_metadata.update(utm_clear_execution=prior, utm_clear_next_stage="vision")
        derived = _handoff(source, result)
        require(state.stage == Stage.MANIPULATION and state.is_paused
                and m.get("utm_clear_next_stage") == "manipulation" and current_clear(derived) == old,
                "unissued removal changed")
        return state.model_copy(deep=True)
    require(old == dict(**scope(state), session_id=old.get("session_id"), task_id=TASK_ID,
                        state="error", success=False, failure_code="UTM_CLEAR_HANDOFF_PREREQUISITES_MISSING")
            and old.get("session_id") and m.get("utm_clear_next_stage") == "vision"
            and not m.get("mtc_clear_execution") and not m.get("fixture_release")
            and not any(row.get("task_id") == TASK_ID or row.get("session_id") == old["session_id"]
                        for row in m.get("manipulation_skill_attempts", {}).values()),
            "not an unissued removal")
    projected = state.model_copy(deep=True)
    projected.run_metadata.pop("utm_clear_execution")
    merge_utm_clear_cycle(projected, Stage.EQUIPMENT, deepcopy(result))
    pending = current_clear(projected)
    require(pending == dict(**scope(state), session_id=old["session_id"], task_id=TASK_ID,
                            state="requested", success=None)
            and projected.run_metadata["utm_clear_next_stage"] == "manipulation",
            "equipment handoff not eligible")
    return projected


def _check_ticket(state, run, memory, workflow):
    if _review_expired(state):
        from app.qm_receipts import completed_measurement
        completed_measurement(state, run, memory, workflow)
        return
    if (state.run_metadata.get("qm_result_review") or {}).get("prior_clearance"):
        from app.qm_receipts import measurement
        _, tickets = measurement(state, run, memory, workflow, reviewed=True)
        require(tickets[-1] == state.run_metadata["workcell"], "not the last approved measurement")
        return
    key, _ = cr._identity(state)
    ticket = state.run_metadata["workcell"]
    rows = [cr.json.loads(line) for line in (run / "workcell.jsonl").read_text().splitlines()]
    require(rows[-1] == ticket and matches(state, ticket) and ticket["operation"] == "measure"
            and ticket["stage"] == "equipment" and ticket["status"] == "completed"
            and not any(r["operation"] == "remove" and matches(state, r) for r in rows),
            "not the latest completed measurement")
    with cr.Workcell(memory).transaction() as db:
        held = sorted(row[0] for row in db.execute("SELECT resource FROM cell_owners WHERE owner=?", (key,)))
        latest = db.execute("SELECT id,operation,status,session FROM cell_steps WHERE owner=? ORDER BY rowid DESC LIMIT 1",
                            (key,)).fetchone()
        blocked = db.execute("SELECT 1 FROM cell_steps WHERE owner=? AND (operation='remove' OR status IN ('running','unknown'))",
                             (key,)).fetchone()
    require(latest and tuple(latest) == (ticket["id"], "measure", "completed", workflow) and not blocked
            and held == state.run_metadata["terminal_review"]["resources"] and "utm_platen" in held
            and [r for r in held if not r.startswith("pickup:")] == ticket["resources"], "changed workcell")


def _check_task(doc, task):
    require(task == dict(task_id=removal.AUTO_TASK, revision=doc["revision"], mode="planning", target="physical")
            and type(doc["revision"]) is int and doc["revision"] > 0 and not doc.get("archived_at")
            and not doc.get("archived") and saved_runs.removal_paths(doc["task"]), "changed disposal task")
    return cr._digest(doc["task"])


def verify(snapshot, plan, root, memory, rid, doc):
    run = run_directory(root, rid, exact_child=True)
    folder = run / "recovery"
    state = OrchestratorState.model_validate(deepcopy(snapshot["state"]))
    idle(state)
    spec = state.current_experiment_spec
    m = state.run_metadata
    native = bool((m.get("qm_result_review") or {}).get("prior_clearance"))
    required_stage = Stage.ERROR if _review_expired(state) else Stage.MANIPULATION if native else Stage.VISION
    require(state.run_id == rid and state.mode == Mode.LIVE and state.stage == required_stage and state.is_paused
            and not snapshot["is_running"] and not plan.get("is_planning_busy")
            and not (folder / "qm_disposal.claim").exists() and not spec.get("dry_run")
            and not any(m.get(k) for k in ("qm_disposal", "approval_blocked_stage", "active_safety_sources",
                "operator_followup_queue", "orchestrator_pending_handoff", "orchestrator_waiting_entry",
                "equipment_terminal_review_retry"))
            and Path(plan["transcript_path"]).resolve().parent == cr._transcript_folder(root, rid, snapshot["state"], plan),
            "not the held live specimen")
    if _review_expired(state):
        return _completed(state, snapshot, plan, run, memory, doc)
    checkpoint = read(folder / "qm_result.json")
    claim = read(folder / "qm_result.claim")
    proof = claim["proof"]
    previous = checkpoint["body"]["snapshot"]["state"]
    workflow = proof["workflow"]
    trial = spec["qm100t_trial"]
    review = m["qm_result_review"]
    schema = "qm_result.v2" if native else "qm_result.v1"
    require(checkpoint["digest"] == cr._digest(checkpoint["body"]) and checkpoint["body"]["schema"] == schema
            and previous["current_experiment_spec"] == spec and previous["experiment_id"] == state.experiment_id
            and previous["run_metadata"]["planning_cycle_contract"] == m["planning_cycle_contract"]
            and all(proof[k] == v for k, v in checkpoint["body"]["proof"].items())
            and matches(state, proof) and proof["clear"] == (review["prior_clearance"] if native else current_clear(state))
            and trial == proof["trial"] == cr.planned_trial(state, spec, trial)
            and claim["run_id"] == rid and claim["operator"]["confirm_review_only"] is True
            and review["workflow"] == workflow and review["attempt_id"] == proof["attempt_id"]
            and review["status"] == "returned" and review["model_accepted"] is True
            and review["actuation_performed"] is False and not review.get("error")
            and review["csv_sha256"] == proof["csv_sha256"] and rr._accepted(memory, proof)
            and cr.transfer_mass.require(state, memory)["sha256"] == (
                proof["mass"] if native else m["compression_review"]["proof"]["mass"]),
            "unverified QM result")
    rt = memory / "equipment_runtime"
    owner = rr.qc.EquipmentRuntimeService(rt / "workflow_decisions").get(workflow)
    data = owner["workflow_result"]["data"]
    last = snapshot["equipment_runtime"]["execution"]
    agent = run / f"runtime/loops/loop-{state.loop_count+1:06d}/equipment_agent"
    if native:
        from app import qm_receipts
        held, tickets = qm_receipts.measurement(state, run, memory, workflow, reviewed=True)
        attempt = qm_receipts.attempt_for(run, state, tickets[-1])
        original = run / tickets[0]["manifest"]
        first = original.parent
        require(original.resolve() == original and first.parent == agent and sorted(agent.glob("attempt-*")) == [first, attempt]
                and proof["files"][-3:] == [cr.digest(first / f) for f in ("result.json","manifest.json","events.jsonl")]
                and claim["removal"] == doc and held == proof["resources"] and proof["restart"] is None
                and review.get("decision") == "paused_after_equipment" and m["guardian_recovery_wait"]["status"] == "reviewed"
                and qm_receipts.registered_flow(state) == checkpoint["body"]["flow"]
                and last == rr.qc.EquipmentRuntimeService(rt).latest(run_id=rid),
                "changed approved terminal checkpoint")
        checked = qm_receipts.receipts(state, memory, first, workflow, data["equipment_skill_flow_execution"],
                                        data["raw_data_export"], last)
        require(all(proof[k] == v for k, v in checked.items()), "device receipts changed")
    else:
        attempt = agent / "attempt-000004"
    result = read(attempt / "result.json")
    require(max(agent.glob("attempt-*")) == attempt and result["status"] == "completed"
            and m["workcell"]["manifest"] == str((attempt / "manifest.json").relative_to(run))
            and owner["recovery"] == dict(operation="terminal_review_only", actuation_performed=False)
            and owner["identity"]["experiment_id"] == state.experiment_id
            and last == rr.qc.EquipmentRuntimeService(rt).get(last["execution_id"]) and last["lifecycle"] == "COMPLETED"
            and last["identity"]["run_id"] == rid and last["identity"]["sequence_id"] == "qm-cycle-" + rr.ORDER[-1]
            and data["equipment_skill_flow_execution"] == read(rt / "equipment_skill_flow_latest" / (trial["profile_id"] + ".json"))
            and data["equipment_result"]["status"] == "verified_complete"
            and data["raw_data_export"]["sha256"] == proof["csv_sha256"]
            and all(m[k] == data[k] for k in ("equipment_result", "utm_data_ready", "equipment_handoff")),
            "changed measurement")
    rr.completed_candidate(owner, checkpoint["body"]["flow"], state)
    for record in (m["equipment_agent_payload"], result["data"]):
        require(record["equipment_workflow_execution_id"] == workflow and
                all(record[k] == data[k] for k in ("equipment_result", "equipment_skill_flow_execution", "utm_data_ready",
                    "equipment_handoff", "next_specimen_readiness", "handoff_eligibility", "raw_data_export")),
                "inconsistent handoff evidence")
    pressure = cr.GuardianAgent._resolve_graph_gate_pressure(state)
    gates = m["guardian_gates"][-2:]
    require(pressure["status"] != "fail" and not pressure["active_gate_count"] and not pressure["active_incident_count"]
            and [r["phase"] for r in gates] == ["pre", "post"] and all(
                r["stage"] == "equipment" and r["run_id"] == rid and r["experiment_id"] == state.experiment_id
                and r["loop_id"] == state.loop_count and r["decision"] == "allow" and r["reason_code"] == "OK"
                for r in gates) and not any(rr.qc.is_active(r) for r in m.get("hardware_alerts", [])), "Guardian hold")
    _check_ticket(state, run, memory, workflow)
    task = spec["removal"]
    task_hash = _check_task(doc, task)
    _handoff(state, data)
    paths = [*cr.paths(run, plan), folder / "qm_result.claim", folder / "qm_result.json",
             attempt / "manifest.json", attempt / "result.json", attempt / "events.jsonl"]
    return state, dict(**scope(state), workflow=workflow, csv_sha256=proof["csv_sha256"], test_no=trial["test_no"],
                       session_id=proof["clear"]["session_id"], task=task, task_sha256=task_hash,
                       transfer_id=m["mtc_execution"]["robot_run_id"], files=[cr.digest(f) for f in paths],
                       owner_hash=cr._digest(owner), **({"native_review": True} if native else {}))


def save(snapshot, plan, root, memory, rid, doc):
    if "equipment_runtime" not in snapshot:
        last = rr.qc.EquipmentRuntimeService(memory / "equipment_runtime").latest(run_id=rid)
        snapshot = dict(snapshot, equipment_runtime=dict(execution=last))
    _, proof = verify(snapshot, plan, root, memory, rid, doc)
    body = dict(schema="qm_disposal.v1", snapshot=snapshot, plan=plan, task=doc, proof=proof)
    claim_recovery(run_directory(root, rid, exact_child=True), "qm_disposal.json", dict(body=body, digest=cr._digest(body)))
    return proof


def load(root, memory, rid):
    path = run_directory(root, rid, exact_child=True) / "recovery/qm_disposal.json"
    require(path.resolve() == path and stat.S_IMODE(path.stat().st_mode) == 0o600, "private checkpoint required")
    env = read(path)
    body = env["body"]
    require(body["schema"] == "qm_disposal.v1" and env["digest"] == cr._digest(body), "invalid checkpoint")
    state, proof = verify(body["snapshot"], body["plan"], root, memory, rid, body["task"])
    require(proof == body["proof"], "evidence changed")
    return state, body["plan"], proof


async def restore(c, rid):
    """Restore the hold only. A stopped robot console must not prevent reading the record."""
    inactive(c)
    require(c._state.stage == Stage.IDLE, "fresh controller required")
    state, plan, proof = load(c._deps.run_root, c._deps.agent_context.paths.memory_root, rid)
    inactive(c)
    require(c._state.stage == Stage.IDLE, "controller changed")
    cr.install_session(c, state, plan)
    return dict(ok=True, status="held", run_id=rid, test_no=proof["test_no"], task=proof["task"],
                session_id=proof["session_id"], actuation_performed=False)


async def _live_checks(state, proof, services):
    from device_bridges.lerobot import live_platen
    surface = await asyncio.to_thread(live_platen.observe, services._lerobot_bridge().rebot_provider)
    require(surface["ready"], surface["note"])
    task = proof["task"]
    doc = await saved_runs._request("GET", "/tasks/" + task["task_id"], "physical")
    require(_check_task(doc, task) == proof["task_sha256"]
            and await saved_runs.reviewed_removal(task["revision"], task["task_id"]), "changed robot task")
    if proof.get("removal_identity"):
        live = await saved_runs.removal_identity(task["revision"], task["task_id"])
        require(live == proof["removal_identity"], "saved task or executable changed")
    frame = await asyncio.to_thread(services._utm_runtime_bridge().frame)
    require(frame.get("ok") and frame.get("runtime_status") == "running" and frame.get("frame_available")
            and frame.get("frame_timestamp") and frame.get("data_url"), "UTM camera unavailable")
    if proof.get("source_session"):
        from app import platen_return
        return frame["frame_timestamp"], await platen_return.robot_check(state, proof)
    await cr.robot_idle(state.run_metadata["mtc_execution"])
    return frame["frame_timestamp"]


def _approve(req, proof):
    require(req.confirm_disposal is True and req.arms_and_path_clear is True and req.platen_and_bin_ready is True
            and req.test_no == proof["test_no"] and req.specimen_id == proof["specimen_id"]
            and req.session_id == proof["session_id"] and req.robot_run_id == proof["transfer_id"]
            and req.task_id == proof["task"]["task_id"] and req.revision == proof["task"]["revision"]
            and req.csv_sha256 == proof["csv_sha256"] and req.task_sha256 == proof["task_sha256"],
            "explicit disposal request for this specimen and revision required")


def _prepare(saved, proof, now, stamp):
    from agents.manipulation.saved_task import payload_for, blockers
    from orchestrator.handoff_boundary import authorization_scope
    from utils.utm_clear_cycle import _execution_allowed
    require(all(_execution_allowed(saved, k) for k in ("manipulation", "lab_equipment", "vision")),
            "live execution not enabled")
    m = saved.run_metadata
    previous = m["orchestrator_observation_task"]
    require(previous["authorization"] == authorization_scope(saved), "changed experiment inputs")
    ready = _handoff(saved, m["equipment_agent_payload"])
    if proof.get("removal_identity"):
        from app.workcell_review import renew_removal
        ready = renew_removal(ready, proof["removal_identity"], confirmed=True)
    else:
        removal.issue(ready, proof["task"])
    # The process-bound seal changed. The orchestrator must review the new entry
    # on the normal route. Preserve the old placement observations for audit.
    md = ready.run_metadata
    prior = md.pop("orchestrator_observation_task")
    md["qm_disposal"] = dict(status="claimed", approved_at=now, frame_time=stamp, prior_observation=prior,
                             prior_clearance=current_clear(saved), session_id=proof["session_id"],
                             workflow=proof["workflow"], task_sha256=proof["task_sha256"])
    request = payload_for(ready, proof["task"], md["specimen_result"], {})
    request.update(confirm_live_execute=True, session_id=proof["session_id"], task_instruction=TASK_ID,
                   source_location="utm_platen", target_location="discard_bin")
    require(removal.authorized(ready) and not request["dry_run"] and not blockers(ready, request)
            and request["research"] == m["mtc_execution"]["research"], "changed specimen or task binding")
    return ready


def _returned(state):
    from agents.manipulation.scene_attempt import active
    review = active(state)
    return bool(review and review.get("platen_return_review") and review["status"]=="confirmed"
                and review["prior_execution"]==state.run_metadata.get("mtc_clear_execution"))


def step_allowed(state, session, first):
    clear = current_clear(state)
    require(not state.is_paused and removal.authorized(state) and clear.get("session_id") == session
            and state.run_metadata["qm_disposal"]["status"] == "submitted"
            and ((first and state.stage == Stage.MANIPULATION and clear["state"] == "requested"
                  and (not state.run_metadata.get("mtc_clear_execution") or _returned(state)))
                 or (not first and state.stage == Stage.VISION and clear["state"] == "waiting"
                     and motion_verified(state, clear))), "outside disposal continuation")


def finished(state, session):
    clear = current_clear(state)
    release = state.run_metadata.get("fixture_release") or {}
    return (state.stage == Stage.ANALYSIS and clear.get("session_id") == session and clear.get("state") == "done"
            and clear.get("success") is True and motion_verified(state, clear) and not clearance_missing(state)
            and matches(state, release) and release.get("released") is True)


async def start(c, rid, req, services):
    inactive(c)
    root = c._deps.run_root
    memory = c._deps.agent_context.paths.memory_root
    state = c._state
    from app import platen_return
    from app.resume_routing import execution_approval_hold
    from contextlib import nullcontext
    from agents.manipulation.scene_attempt import admitted
    directory = run_directory(root,rid,exact_child=True)
    retry = (directory/"recovery/platen_return.json").exists()
    loader = platen_return.load if retry else load
    saved, _, proof = loader(root, memory, rid)
    _approve(req, proof)

    def held():
        if retry:
            # gate_for rejects any unrelated or additional active condition.
            return platen_return.gate_for(state) != proof["gate"] or execution_approval_hold(c)
        return _guardian_resume_hold(c)

    if req.continue_results:
        from orchestrator.cycle_progress import is_final_review
        require(proof.get("native_review") and is_final_review(saved)
                and not saved.run_metadata.get("specimen_pipeline"), "not the admitted final result route")
    require(state == saved and not held() and not c._is_planning_test_spec(state.current_experiment_spec),
            "held result changed")
    stamp = await _live_checks(saved, proof, services)
    if rejection := await c._plc_service_start_rejection():
        return rejection
    inactive(c)
    require(c._state is state and state == saved and not held(), "changed while checking robot")
    now = datetime.now(timezone.utc).isoformat()
    fresh, _, checked = loader(root, memory, rid)
    require(fresh == saved and proof == checked, "changed removal evidence")
    if retry:
        stamp, token = stamp
        ready = platen_return.prepare(saved,proof,now,stamp,token)
    else:
        ready = _prepare(saved, proof, now, stamp)
        _check_ticket(saved, directory, memory, proof["workflow"])
    claim_recovery(directory, "platen_return.claim" if retry else "qm_disposal.claim",
                   dict(run_id=rid, confirmed_at=now, operator=req.model_dump(), proof=proof, frame_time=stamp))

    async def continuation():
        try:
            idle(state)
            require(c._state is state and state == saved and not c._active_safety_sources()
                    and not held(), "disposal admission changed")
            spec = deepcopy(ready.current_experiment_spec)
            state.run_metadata = ready.run_metadata
            state.current_experiment_spec = spec
            state.agent_status = ready.agent_status
            review = state.run_metadata["qm_disposal"]
            review["status"] = "submitted"
            state.is_paused = False
            if retry or proof.get("removal_identity"):
                state.stage = ready.stage
            from experiments import task_admission
            admission = (task_admission.admitted(state) if proof.get("declined_step") else
                         admitted(state,state.run_metadata["platen_retry"]) if retry else nullcontext())
            with admission:
                result = await c._run_planning_loop_tail(
                    spec, cycle_index=state.loop_count + 1, total_cycles=c._planning_cycle_limit(spec),
                    resume_stage=Stage.MANIPULATION, disposal_session=proof["session_id"])
            review["decision"] = result["decision"]
            if retry and result["decision"]=="disposal_verified":
                platen_return.settle(state,proof["session_id"],directory)
        except Exception as exc:
            state.run_metadata.setdefault("qm_disposal", {})["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            if c._state is state:
                state.is_paused = True
                review = state.run_metadata.setdefault("qm_disposal", {})
                review.update(status="returned", verified=finished(state, proof["session_id"]))
                await c._emit_control_event("qm_disposal.returned", "Disposal continuation returned.",
                    dict(run_id=rid, decision=review.get("decision"), verified=review["verified"], error=review.get("error")))
        if (req.continue_results and c._state is state and review.get("verified") is True
                and not review.get("error") and review.get("decision") == "disposal_verified"):
            from app import result_continuation, saved_runs as checkpoints
            try:
                await result_continuation.after_disposal(c, proof["session_id"])
            except checkpoints.ERRORS as exc:
                state.is_paused = True
                await c._emit_control_event("results.held", "Results remain on hold after verified disposal.",
                    dict(run_id=rid, error=str(exc)))

    c._set_planning_handoff_task(asyncio.create_task(continuation()))
    return dict(ok=True, status="disposal_and_results" if req.continue_results else "disposal_only", run_id=rid, session_id=proof["session_id"], test_no=proof["test_no"])
