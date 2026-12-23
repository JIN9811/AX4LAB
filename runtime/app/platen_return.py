"""A failed observation is eligible only while the original press and workcell still match.

The passive checkpoint grants no motion. The latest paired Console/worker
receipts, HOME support and the registered owner's full fresh view are required
at execution. Only the matching workcell step can be superseded.
"""
from contextlib import closing
from copy import deepcopy
import hashlib
from pathlib import Path
import re
import sqlite3
import stat
from types import SimpleNamespace
from app import qm_disposal as qd
from app.qm_disposal import (cr, rr, read, require, idle, run_directory, claim_recovery, OrchestratorState,
                              Stage, Mode, scope, matches, current_clear, TASK_ID, removal)


def _admission_gates(state, pressure):
    """A tool rejection and its MAN result can report the same non-start."""
    from experiments.task_admission import declined
    m = state.run_metadata
    receipt = m["mtc_clear_execution"]["receipt"]
    refusal = receipt["failure_code"]
    ids = [r["gate_id"] for r in pressure["active_gates"]]
    gates = [g for g in m["guardian_gates"] if g["gate_id"] in ids]
    require(declined(state, legacy=True) and not pressure["active_incident_count"]
            and len(ids) == len(gates) == pressure["active_gate_count"] and 1 <= len(ids) <= 2
            and [g["phase"] for g in gates] in (["post"], ["action", "post"])
            and gates[-1]["audit_log"]["agent_attempt"]["task_id"] == TASK_ID,
            "unrelated controller or Guardian incident")
    for g in gates:
        require(g["run_id"] == state.run_id and g["experiment_id"] == state.experiment_id
                and g["loop_id"] == state.loop_count and g["stage"] == "manipulation"
                and g["agent"] == "manipulation_agent" and g["decision"] == "block"
                and g["audit_log"]["specimen_id"] == state.current_experiment_spec["specimen_id"]
                and (g["phase"] != "action" or (g["tool"] == "lerobot.manipulation.start"
                     and g["action"] == "post_tool_call")), "unrelated Guardian hold")
        blocked = [(a["reason_code"], a["source_path"], a["message"]) for a in g["alarms"]
                   if a["severity"] != "warning"]
        required = ("MISSING_REQUIRED_INPUT", "payload", "RS_REMOVAL_EVIDENCE_REQUIRED")
        allowed = {(refusal, "payload", receipt["message"])} if g["phase"] == "action" else {
            required, (refusal, "payload.utm_clear_execution.task_failure", receipt["message"])}
        require(blocked and set(blocked) <= allowed and (g["phase"] == "action" or required in blocked),
                "unrelated blocking condition")
    return ids


def gate_for(state):
    m = state.run_metadata
    gate = m["guardian_gates"][-1]
    pressure = cr.GuardianAgent._resolve_graph_gate_pressure(state)
    from experiments.task_admission import declined
    if declined(state, legacy=True):
        return _admission_gates(state, pressure)
    require(pressure["active_gate_count"] == 1 and not pressure["active_incident_count"]
            and pressure["active_gates"][0]["gate_id"] == gate["gate_id"]
            and gate["phase"] == "post" and gate["stage"] == "manipulation" and gate["decision"] == "block"
            and gate["agent"] == "manipulation_agent" and gate["reason_code"] == "MISSING_REQUIRED_INPUT"
            and gate["run_id"] == state.run_id and gate["experiment_id"] == state.experiment_id
            and gate["loop_id"] == state.loop_count and gate["audit_log"]["agent_attempt"]["task_id"] == TASK_ID
            and [(a["reason_code"], a["source_path"], a["message"]) for a in gate["alarms"]
                 if a["severity"] == "blocking"] == [("MISSING_REQUIRED_INPUT","payload","RS_REMOVAL_EVIDENCE_REQUIRED")]
            and all(a["severity"] in {"warning","blocking"} for a in gate["alarms"]), "unrelated Guardian hold")
    return gate["gate_id"]


def ticket(state, run, memory, workflow):
    key, _ = cr._identity(state)
    m = state.run_metadata
    old = m["workcell"]
    clear = current_clear(state)
    from experiments.task_admission import declined
    journal = [cr.json.loads(line) for line in (run/"workcell.jsonl").read_text().splitlines()]
    rows = [r for r in journal if matches(state, r) and r["operation"] in ("transfer","measure","remove")]
    final_status = "unknown"
    if declined(state, legacy=True):
        require(rows and journal[-1] == old and matches(state, old)
                and (old == rows[-1] or (old["operation"] == "guardian" and old["status"] == "completed"
                     and journal[-3] == rows[-1] and journal[-2]["id"] == old["id"]
                     and journal[-2]["status"] == "running")), "different operation after refusal")
        old = rows[-1]
        if old["status"] == "refused":
            require(old.get("not_dispatched") is True and declined(state), "not a refused step")
            final_status = "refused"
    ops = [(r["operation"],r["status"]) for r in rows[1::2]]
    reconciled = ops[:1] == [("transfer", "unknown")]
    if reconciled:
        ops = ops[1:]
    require(ops in ([("transfer","completed"),("measure","completed"),("remove",final_status)],
                    [("transfer","completed"),("measure","unknown"),("measure","completed"),("remove",final_status)])
            and old == rows[-1] and old["stage"] == "manipulation" and old["mode"] == "live"
            and all(a["status"]=="running" and a["id"]==b["id"] and a["resources"]==b["resources"]
                    and a["operation"]==b["operation"] for a,b in zip(rows[::2],rows[1::2],strict=True)),
            "different physical history")
    with closing(sqlite3.connect(cr.Workcell(memory).path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        db.execute("BEGIN")
        held = sorted(r[0] for r in db.execute("SELECT resource FROM cell_owners WHERE owner=?", (key,)))
        steps = [tuple(row) for row in db.execute(
            "SELECT id,operation,status,session FROM cell_steps WHERE owner=? AND ended IS NOT NULL ORDER BY rowid",(key,))]
        require(not db.execute("SELECT 1 FROM cell_steps WHERE owner=? AND ended IS NULL",(key,)).fetchone(),
                "physical request outstanding")
    if reconciled:
        # A superseded transfer is valid only with the same owner's verified replacement.
        m = state.run_metadata
        retry = m.get("scene_retry") or {}
        receipt = m["mtc_execution"]["receipt"]
        require(len(steps) >= 2 and retry.get("status") == "verified" and retry["operator_confirmed"] is True
                and retry["source"] == receipt["retry_of"] and retry["approval"] == receipt["retry_approval"]
                and steps[0] == (retry["step"], "transfer", "superseded", retry["session"])
                and retry["step"] == rows[0]["id"] and retry["replacement_step"] == rows[2]["id"]
                and steps[1][3] == retry["retry_session"] == m["manipulation_result"]["session_id"]
                and rows[0]["resources"] == held, "unverified prior transfer")
        rows, steps = rows[2:], steps[1:]
    require(steps and steps[0][3] and steps[0][:3] == (rows[0]["id"],"transfer","completed")
            and steps[1:-1] == [(r["id"],"measure","superseded" if r["status"]=="unknown" else "completed",workflow)
                                for r in rows[3:-2:2]]
            and steps[-1] == (old["id"],"remove",final_status,clear["session_id"])
            and "utm_platen" in held and held == rows[0]["resources"]
            and all([h for h in held if not h.startswith("pickup:")] == r["resources"] for r in rows[2:]),
            "different physical owner")
    return rows[-3]


def _journal_prefix(path, digest):
    """An earlier admission hashed the journals before the new attempt appended events."""
    checksum = hashlib.sha256()
    with path.open("rb") as stream:
        for line in stream:
            checksum.update(line)
            if checksum.hexdigest() == digest:
                return True
    return False


def _failed_attempt(folder, old, clear, *, refused=False):
    """Match the submitted removal and terminal status. This certifies no return to HOME."""
    calls = [event for line in (folder/"events.jsonl").read_text().splitlines()
             if (event := cr.json.loads(line))["event"] in {"tool_started", "tool_result"}]
    starts = [e["payload"]["data"] for e in calls if e["event"] == "tool_started"
              and e["payload"]["tool"] == "lerobot.manipulation.start"]
    result = read(folder/"result.json")
    if refused:
        require(len(calls) == 2 and calls[0]["event"] == "tool_started", "unexpected console activity")
    last = "lerobot.manipulation.start" if refused else "lerobot.manipulation.status"
    require(starts == [{k: old[k] for k in ("mtc_task","research","runtime_mode","confirm_live_execute","dry_run")}]
            and calls[-1]["event"] == "tool_result" and calls[-1]["payload"]["tool"] == last
            and calls[-1]["payload"]["data"] == old["receipt"] and result["status"] == "failed"
            and result["data"]["utm_clear_execution"] == clear, "changed removal receipt")


def _completed_handoff(state, run, memory, body, claim, measurement, shot, files):
    """Revalidate the ordinary, completed QM route which required only a new removal review."""
    from orchestrator.result_evidence import _measurement
    m = state.run_metadata
    prior = OrchestratorState.model_validate(body["snapshot"]["state"])
    original = body["proof"]
    task = state.current_experiment_spec["removal"]
    task_hash = original_task_hash(state, task, m["mtc_clear_execution"]["receipt"])
    qd._approve(SimpleNamespace(**claim["operator"]), original)
    rows = [r for line in files[0].read_text().splitlines() if matches(state,r := cr.json.loads(line))]
    require(qd._review_expired(prior) and prior.run_id == state.run_id and prior.loop_count == state.loop_count
            and rows[-4] == measurement and rows[-3] == prior.run_metadata["workcell"]
            and rows[-2]["operation"] == "remove" and rows[-1] == m["workcell"]
            and original["resources"] == next(r["resources"] for r in rows if r["operation"] == "transfer")
            and original["mass"] == m["transfer_mass"]["sha256"]
            and original["task"] == task and original["removal_identity"] == m["rs_preparation"]["removal_review"]["identity"]
            and (body["task"] is None or qd._check_task(body["task"],task) == task_hash)
            and not m.get("qm_result_review") and not prior.run_metadata.get("qm_result_review")
            and not any((run/"recovery"/f).exists() for f in ("qm_result.claim","qm_result.json"))
            and m["qm_disposal"]["prior_clearance"] == current_clear(prior)
            and m["qm_disposal"]["prior_observation"] == prior.run_metadata["orchestrator_observation_task"]
            and m["qm_disposal"]["approved_at"] == claim["confirmed_at"]
            and all(original[k] == v for k,v in _measurement(state,run).items()) and rr._accepted(memory,original)
            and all(_journal_prefix(f,d) for f,d in zip(files,original["files"][:3],strict=True))
            and original["files"][3:] == [cr.digest(shot/f) for f in ("manifest.json","result.json","events.jsonl")],
            "changed original QM handoff")
    return task_hash


def original_task_hash(state, task, record):
    """Bind the ordinary path to the pre-fabrication review and the terminal XML receipt."""
    preparation = state.run_metadata.get("rs_preparation")
    require(isinstance(preparation, dict) and preparation.get("phase") == "ready"
            and preparation.get("run_id") == state.run_id, "missing workcell preparation")
    review = preparation.get("removal_review")
    require(matches(state, review) and review.get("experiment_id") == state.experiment_id
            and review.get("task") == task and removal.matches_identity(task, review.get("identity"))
            and record.get("xml_sha256") == review["identity"]["xml_sha256"], "unbound disposal task")
    return review["identity"]["task_sha256"]


def _removal_attempt(run, state, refused):
    rid, m, spec = state.run_id, state.run_metadata, state.current_experiment_spec
    old, clear = m["mtc_clear_execution"], current_clear(state)
    record = old["receipt"]
    ticket_row = m["workcell"]
    if refused:
        ticket_row = next(r for line in reversed((run/"workcell.jsonl").read_text().splitlines())
                          if (r := cr.json.loads(line))["operation"] == "remove" and matches(state, r))
    path = run / ticket_row["manifest"]
    agent = run/f"runtime/loops/loop-{state.loop_count+1:06d}/manipulation_agent"
    require(path.resolve()==path and path.name=="manifest.json" and path.parent.parent==agent
            and path.parent==max(agent.glob("attempt-*")), "changed manipulation archive")
    manifest = read(path)
    require(manifest["execution_id"]==ticket_row["execution_id"] and manifest["manifest_path"]==ticket_row["manifest"]
            and manifest["agent"]=="manipulation_agent" and manifest["status"]=="failed"
            and manifest["run_id"]==rid and manifest["loop_index"]==state.loop_count
            and manifest["experiment_id"]==state.experiment_id and manifest["specimen_id"]==spec["specimen_id"]
            and not manifest["pending_tools"] and not manifest["archive_errors"],"incomplete manipulation archive")
    if refused:
        _failed_attempt(path.parent, old, clear, refused=True)
    elif "UTM platen pickup unavailable:" not in record["error"]:
        # Other terminal failures can be preserved for inspection. Only robot_check()
        # with the owner's separate return token can later admit a physical retry.
        _failed_attempt(path.parent, old, clear)
    return ticket_row, path


def verify(snapshot, plan, root, memory, rid):
    run = run_directory(root,rid,exact_child=True)
    folder = run/"recovery"
    state = OrchestratorState.model_validate(deepcopy(snapshot["state"]))
    idle(state)
    m, spec = state.run_metadata, state.current_experiment_spec
    require(state.run_id == rid and state.mode == Mode.LIVE and state.stage == Stage.GUARDIAN
            and state.is_paused and not snapshot["is_running"] and not plan.get("is_planning_busy")
            and not (folder/"platen_return.claim").exists() and not (folder/"results.json").exists()
            and not spec.get("dry_run") and not any(m.get(k) for k in (
                "platen_retry","fixture_release","specimen_pipeline","approval_blocked_stage","active_safety_sources",
                "operator_followup_queue","orchestrator_pending_handoff","orchestrator_waiting_entry"))
            and Path(plan["transcript_path"]).resolve().parent == cr._transcript_folder(root,rid,snapshot["state"],plan)
            and not any(rr.qc.is_active(a) for a in m.get("hardware_alerts",[])), "not a stationary observation failure")
    gate = gate_for(state)
    from experiments.task_admission import declined
    refused = declined(state, legacy=True)
    clear = current_clear(state)
    transfer = m["mtc_execution"]
    old = m["mtc_clear_execution"]
    record = old["receipt"]
    task = spec["removal"]
    attempt, = [r for r in m["manipulation_skill_attempts"].values() if r["task_id"]==TASK_ID]
    require(task["task_id"] == removal.AUTO_TASK and task["target"] == "physical" and task["mode"] == "planning"
            and old["mtc_task"] == task and old["confirm_live_execute"] is True and old["dry_run"] is False
            and old["research"] == transfer["research"]
            and (refused or record["research"] == dict(old["research"],target="physical"))
            and transfer["status"] == transfer["receipt"]["status"] == "SUCCEEDED"
            and transfer["robot_run_id"] == transfer["receipt"]["robot_run_id"]
            and clear["state"] == "error" and clear["success"] is False and clear["task_id"] == TASK_ID
            and clear["failure_code"] == "RS_REMOVAL_EVIDENCE_REQUIRED" and not clear.get("removal_evidence")
            and clear["session_id"] == attempt["session_id"] and not attempt.get("history")
            and attempt["run_id"] == rid and attempt["loop_id"] == state.loop_count
            and old["runtime_mode"] == "live", "invalid removal task")
    require(refused or (
            record["execution_target"] == "physical" and old["status"] == record["status"] == "FAILED"
            and record["robot_run_id"] == record["id"] == old["robot_run_id"] and record["plan_only"] is False
            and record["finished_at"] and all(task[k]==record[k] for k in ("mode","revision","task_id"))
            and record["error"] and old["runtime_mode"] == "live"
            and not any(k in record for k in ("utm_removal","retry_of","pickup_execution","utm_placement","attachment"))),
            "not the first terminal removal failure")
    trial = spec["qm100t_trial"]
    result = m["equipment_agent_payload"]
    workflow = result["equipment_workflow_execution_id"]
    measurement = ticket(state,run,memory,workflow)
    from app import qm_receipts
    shot = qm_receipts.attempt_for(run,state,measurement)
    files = cr.paths(run,plan)
    if m.get("qm_disposal"):
        claim = read(folder/"qm_disposal.claim")
        env = read(folder/"qm_disposal.json")
        body = env["body"]
        prior = body["snapshot"]["state"]
        original = body["proof"]
        review = m["qm_disposal"]
        require(body["schema"]=="qm_disposal.v1" and env["digest"] == cr._digest(body)
                and claim["proof"] == original and claim["operator"]["confirm_disposal"] is True
                and claim["run_id"] == rid and original.get("native_review") is True and matches(state,original),
                "changed disposal approval")
        if original.get("removal_identity"):
            task_hash = _completed_handoff(state,run,memory,body,claim,measurement,shot,files)
        else:
            task_hash = cr._digest(read(folder/"qm_result.claim")["removal"]["task"])
            require(prior["run_metadata"]["workcell"] == measurement
                    and m["qm_result_review"] == prior["run_metadata"]["qm_result_review"]
                    and qd._check_task(body["task"],task) == task_hash, "changed reviewed measurement")
            files += [folder/"qm_result.claim",folder/"qm_result.json"]
        require(review["workflow"] == workflow == original["workflow"]
                and review["status"]=="returned" and review["verified"] is False and not review.get("error")
                and review["decision"] == "disposal_review_required"
                and review["session_id"] == original["session_id"] == clear["session_id"]
                and review["task_sha256"] == original["task_sha256"] == task_hash
                and prior["experiment_id"] == state.experiment_id
                and dict(prior["current_experiment_spec"],removal_review=spec["removal_review"]) == spec
                and original["transfer_id"] == transfer["robot_run_id"]
                and all(m[k]==prior["run_metadata"][k] for k in ("planning_cycle_contract","mtc_execution",
                    "transfer_mass","equipment_agent_payload","utm_verifications"))
                and original["csv_sha256"] == result["raw_data_export"]["sha256"], "changed handoff")
        files[3:3] = [folder/"qm_disposal.claim",folder/"qm_disposal.json"]
    else:
        # Uninterrupted Live work uses the task pinned before any motion.
        require(not (folder/"qm_disposal.claim").exists() and not (folder/"qm_result.claim").exists()
                and measurement["status"]=="completed", "different measurement path")
        identity = m["rs_preparation"]["removal_review"]["identity"] if refused else record
        task_hash = original_task_hash(state, task, identity)
    rt = memory/"equipment_runtime"
    owner = rr.qc.EquipmentRuntimeService(rt/"workflow_decisions").get(workflow)
    require(cr.planned_trial(state,spec,trial)==trial and cr.transfer_mass.require(state,memory)["sha256"]==m["transfer_mass"]["sha256"]
            and owner["workflow_result"]["success"] is True and result["raw_data_export"]==owner["workflow_result"]["data"]["raw_data_export"]
            and (not m.get("qm_disposal") or original["owner_hash"] == cr._digest(owner))
            and cr.digest(Path(result["raw_data_export"]["path"])) == result["raw_data_export"]["sha256"],
            "changed trial results")
    ticket_row, path = _removal_attempt(run, state, refused)
    files += [a/f for a in (shot,path.parent) for f in ("manifest.json","events.jsonl","result.json")]
    source = ticket_row["id"] if refused else record["id"]
    extra = {}
    if refused:
        extra = dict(declined_step=ticket_row, removal_identity=m["rs_preparation"]["removal_review"]["identity"])
    return dict(**scope(state),**extra,workflow=workflow,task=task,task_sha256=task_hash,source=source,
                source_session=clear["session_id"],session_id=clear["session_id"]+"-"+source,gate=gate,
                test_no=trial["test_no"],csv_sha256=result["raw_data_export"]["sha256"],native_review=True,
                transfer_id=transfer["robot_run_id"],files=[cr.digest(f) for f in files])


def save(snapshot, plan, root, memory, rid):
    proof = verify(snapshot,plan,root,memory,rid)
    body = dict(schema="platen_return.v1",snapshot=snapshot,plan=plan,proof=proof)
    claim_recovery(run_directory(root,rid,exact_child=True),"platen_return.json",dict(body=body,digest=cr._digest(body)))
    return proof


def _checkpoint(root, rid):
    path = run_directory(root,rid,exact_child=True)/"recovery/platen_return.json"
    require(path.resolve()==path and stat.S_IMODE(path.stat().st_mode)==0o600, "private checkpoint required")
    env = read(path)
    body = env["body"]
    require(body["schema"]=="platen_return.v1" and env["digest"]==cr._digest(body),"invalid checkpoint")
    return body


def declined_close(root, memory, owner, step, binding):
    """Reconcile a legacy pre-dispatch refusal. No resume and no assay data access."""
    from experiments.task_admission import declined
    rid, loop, specimen = cr.json.loads(owner)
    run = run_directory(root, rid, exact_child=True)
    file = run/"recovery/platen_return.json"
    if not file.is_file() or file.with_suffix(".claim").exists():
        return None
    body = _checkpoint(root, rid)
    proof = body["proof"]
    if not proof.get("declined_step"):
        return None
    state = OrchestratorState.model_validate(body["snapshot"]["state"])
    meta = state.run_metadata
    require((state.run_id, state.loop_count, state.current_experiment_spec["specimen_id"]) == (rid, loop, specimen)
            and state.mode == Mode.LIVE and state.experiment_id == binding["experiment_id"]
            and declined(state, legacy=True) and not binding.get("remove")
            and binding["transfer"]["job"] == proof["transfer_id"] == meta["mtc_execution"]["robot_run_id"]
            and proof["task"] == meta["mtc_clear_execution"]["mtc_task"] == state.current_experiment_spec["removal"]
            and proof["source_session"] == step["session"] == current_clear(state)["session_id"]
            and proof["source"] == step["id"] and proof["workflow"] == meta["equipment_agent_payload"]["equipment_workflow_execution_id"],
            "different closed owner")
    ticket(state, run, memory, proof["workflow"])
    row, _ = _removal_attempt(run, state, True)
    require(row == proof["declined_step"] and row["id"] == step["id"]
            and row["operation"] == step["operation"] == "remove"
            and row["status"] == step["status"] == "unknown" and step["ended"], "changed closed step")
    return state, proof


def load(root, memory, rid):
    body = _checkpoint(root, rid)
    proof = verify(body["snapshot"],body["plan"],root,memory,rid)
    require(body["proof"]==proof, "changed observation receipt")
    return OrchestratorState.model_validate(body["snapshot"]["state"]),body["plan"],proof


async def restore(c,rid):
    qd.inactive(c)
    require(c._state.stage == Stage.IDLE, "fresh controller required")
    state,plan,proof = load(c._deps.run_root,c._deps.agent_context.paths.memory_root,rid)
    qd.inactive(c)
    require(c._state.stage==Stage.IDLE,"controller changed")
    cr.install_session(c,state,plan)
    return dict(ok=True,status="held",run_id=rid,test_no=proof["test_no"],actuation_performed=False)


async def return_receipt(state, proof):
    """Verify the failure at the original device owner. No commands in this check."""
    bridge = qd.saved_runs
    original = state.run_metadata["mtc_clear_execution"]
    latest = (await bridge._request("GET","/runs","physical"))["runs"]
    if proof.get("declined_step"):
        # There is no failed console task on this path. Require the same
        # successful transfer as the latest task and no matching removal.
        from experiments.task_admission import declined
        transfer = state.run_metadata["mtc_execution"]
        prior = transfer["receipt"]
        expected = dict(original["research"], target="physical")
        require(declined(state, legacy=True) and latest and latest[0]["id"] == proof["transfer_id"]
                == prior["robot_run_id"] and latest[0]["status"] == "SUCCEEDED"
                and prior["research"] == expected
                and not any(row.get("research") == expected and row.get("task_id") == proof["task"]["task_id"]
                            for row in latest), "console history changed after start refusal")
        request = {k: transfer[k] for k in ("mtc_task", "research", "robot_run_id")}
        require(prior == await bridge._call("status", request), "different completed transfer")
        return cr._digest([proof["declined_step"], prior, original])
    failed = await bridge._request("GET","/runs/"+proof["source"],"physical")
    token = failed.get("platen_return_review")
    expected = bridge.receipt(failed, diagnostics=True) if "first_failure" in original["receipt"] else bridge.receipt(failed)
    require(latest and latest[0]["id"] == proof["source"] and latest[0]["status"]=="FAILED"
            and original["receipt"] == {"ok":True, **expected}
            and isinstance(token,str) and re.fullmatch("[0-9a-f]{64}",token),"missing paired observation returns")
    return token


async def robot_check(state, proof):
    """Recheck the original receipt and current robot together at execution."""
    token = await return_receipt(state, proof)
    health = await qd.saved_runs._request("GET","/status","physical")
    b = health["backend"]
    require(not health.get("active_run") and b["ready"] is True and b["busy"] is False
            and b["connected"] is True and b["recovery_required"] is False and not b.get("attachment")
            and b["environment"]=="physical" and b["mode"]=="planning" and not b.get("unresolved")
            and b["execution_recovery"]["state"]=="ready" and b["execution_recovery"].get("home_hold") is True,
            "both arms must be supported at HOME and ready")
    return token


def prepare(saved, proof, now, stamp, token):
    from agents.manipulation.startup_retry import _scope
    from uuid import uuid4
    from utils.utm_clear_cycle import _execution_allowed
    from agents.manipulation.saved_task import payload_for, blockers
    require(all(_execution_allowed(saved,k) for k in ("manipulation","lab_equipment","vision"))
            and gate_for(saved)==proof["gate"] and token, "observation return changed")
    ready = saved.model_copy(deep=True)
    m = ready.run_metadata
    removal.issue(ready, proof["task"])
    request = payload_for(ready, proof["task"], m["specimen_result"], {})
    request.update(confirm_live_execute=True,session_id=proof["session_id"],task_instruction=TASK_ID,
                   source_location="utm_platen",target_location="discard_bin")
    require(not request["dry_run"] and not blockers(ready,request) and removal.authorized(ready)
            and request["research"] == m["mtc_clear_execution"]["research"], "changed task")
    if step := proof.get("declined_step"):
        # A refused request has no robot ID. Archive it and admit the first
        # real dispatch using MAN's pre-start retry path, never scene_retry.
        prior = m["mtc_clear_execution"]
        require(token == cr._digest([step, m["mtc_execution"]["receipt"], prior])
                and step["id"] == proof["source"] and not m.get("manipulation_startup_retry"),
                "refusal no longer matches")
        attempt, = [r for r in m["manipulation_skill_attempts"].values() if r["task_id"] == TASK_ID]
        require(attempt["session_id"] == proof["source_session"] and not attempt.get("history"),
                "changed manipulation claim")
        m["removal_admission"] = dict(status="confirmed", gate=proof["gate"], session=attempt["session_id"],
            prior_execution=m.pop("mtc_clear_execution"), prior_wait=m.pop("guardian_recovery_wait", None),
            retry_session=proof["session_id"], step=step["id"], resources=step["resources"], prior_status=step["status"])
        m["manipulation_startup_retry"] = dict(scope=_scope(ready), status="ready", session_id=attempt["session_id"])
        attempt["retry_ready"] = True
    else:
        m["platen_retry"] = dict(scope=_scope(ready),status="confirmed",source=proof["source"],gate=proof["gate"],
                operator_confirmed=True,approval=uuid4().hex,session=proof["source_session"],retry_session=proof["session_id"],
                step=m["workcell"]["id"],resources=m["workcell"]["resources"],platen_return_review=token,
                prior_execution=deepcopy(m["mtc_clear_execution"]),prior_disposal=m.get("qm_disposal"))
    m["qm_disposal"] = dict(status="claimed",approved_at=now,frame_time=stamp,session_id=proof["session_id"],
            prior_observation=m.pop("orchestrator_observation_task",None),prior_clearance=current_clear(ready),
            workflow=proof["workflow"],task_sha256=proof["task_sha256"])
    m.update(utm_clear_execution=dict(**scope(ready),session_id=proof["session_id"],task_id=TASK_ID,
                                       state="requested",success=None), utm_clear_next_stage="manipulation")
    ready.stage = Stage.MANIPULATION
    return ready


def settle(state, session, directory):
    """Resolve exactly the earlier observation gate after both removal and Vision."""
    m = state.run_metadata
    refused = m.get("removal_admission")
    retry = refused or m["platen_retry"]
    fresh = m["mtc_clear_execution"]
    receipt = fresh["receipt"]
    gate_ids = retry["gate"] if refused else [retry["gate"]]
    gates = [e for e in m["guardian_gates"] if e["gate_id"] in gate_ids]
    require(gate_ids and len(gates) == len(gate_ids), "changed admission gates")
    last = m["guardian_gates"][-1]
    rows = [cr.json.loads(line) for line in (directory / "workcell.jsonl").read_text().splitlines()]
    last_removal = next(r for r in reversed(rows) if r["operation"] == "remove" and matches(state,r))
    if refused:
        claim = m["manipulation_startup_retry"]
        require(retry["status"] == "reserved" and claim["status"] == "started"
                and claim["session_id"] == retry["session"] and claim["retry_session_id"] == session
                and not receipt.get("retry_of") and not retry["prior_execution"].get("robot_run_id"),
                "unmatched first dispatch")
    else:
        require(retry["status"] == "submitted" and fresh["robot_run_id"] != retry["source"] == receipt["retry_of"]
                and receipt["retry_approval"] == retry["approval"] and retry["prior_execution"]["status"]=="FAILED",
                "unmatched observation retry")
    require(qd.finished(state,session) and retry["retry_session"]==session
            and fresh["status"] == receipt["status"] == "SUCCEEDED"
            and last_removal["id"] == retry["replacement_step"] and last_removal["status"] in ("completed","waiting")
            and rows[-1]==m["workcell"] and m["workcell"]["operation"]=="vision"
            and last["phase"]=="post" and last["stage"]=="vision" and last["ok_for_next_stage"] is True
            and last["decision"] in ("allow","allow_with_warning"), "unverified observation retry")
    # Preserve the original alarm and incident. Retire only this condition,
    # using the fresh release receipt as evidence for the Guardian projection.
    for gate in gates:
        audit = gate["audit_log"]
        audit.update(lifecycle="resolved",resolved_by=last["gate_id"],resolved_at=last["created_at"],
                     resolution="verified_first_dispatch" if refused else "verified_platen_observation_retry",
                     resolution_evidence=dict(source=retry["step"] if refused else retry["source"],
                                              replacement=fresh["robot_run_id"],session_id=session))
    retry.update(status="verified",replacement=fresh["robot_run_id"])
