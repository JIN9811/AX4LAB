"""Validate a completed QM session and repeat only its terminal decision."""
import asyncio
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4
import stat

from agents.equipment.qm100t_cycle import ORDER
from agents.equipment.recovery import completed_candidate
from app import compression_recovery as cr
from app import qm_collection_review as qc
from app.compression_recovery import (require, read, idle, inactive, run_directory, claim_recovery,
                                      OrchestratorState, Mode, Stage)
from utils.equipment_skill_runtime import canonical_sha256
from utils.utm_clear_cycle import matches, scope

BUDGET_ERROR = "ContextBudgetExceeded: decision could not be validated"


def _decision_receipts(decisions):
    # The archive redacts token counters and secret-like fields deep inside
    # the prompt. Compare the decisions and response identities, not telemetry.
    return [({k: v for k, v in d.items() if k not in ("evidence", "response_attempts")},
             [{k: v for k, v in a.items() if k != "usage"} for a in d["response_attempts"]],
             d["evidence"]["evidence_refs"], d["evidence"]["success"]) for d in decisions]


def _result_gate(state):
    """Resolve only the active result-validation gate, even after a Guardian review."""
    m = state.run_metadata
    pressure = cr.GuardianAgent._resolve_graph_gate_pressure(state)
    require(pressure["active_gate_count"] == 1 and not pressure["active_incident_count"]
            and len(pressure["active_gates"]) == 1 and not any(
                qc.is_active(row) for row in m.get("hardware_alerts", [])), "multiple active holds")
    gate_id = pressure["active_gates"][0]["gate_id"]
    gate, = [r for r in m["guardian_gates"] if r["gate_id"] == gate_id]
    decisions = m["equipment_agent_payload"]["equipment_decisions"]
    d = decisions[-1]
    attempts = d["response_attempts"]
    # Earlier versions stored only the raw response digest and 'parsed'.
    # A real operator decision, tool/argument mismatch or stale response cannot be repaired.
    malformed = (d["error"] == "ValueError: decision could not be validated" and d["llm_used"] is True
        and bool(attempts) and all(
            a.get("finish_reason") == "tool_calls" and len(a.get("sha256", "")) == 64 and
            ((a["status"] == "parsed" and not a.get("validation")) or
             (a["status"] == "rejected" and a.get("validation") in {"duplicate_refs", "missing_refs"}))
            for a in attempts))
    budget = d["error"] == BUDGET_ERROR and d["llm_used"] is False and attempts == []
    code = "EQUIPMENT_WORKFLOW_REVIEW_REQUIRED"
    require((malformed or budget) and d["phase"] == "terminal_review"
            and d["failure_code"] == "EQUIPMENT_REVIEW_REQUIRED" and d["status"] == "review_required"
            and d["scope_valid"] is True and d["request"] is None and len(decisions) >= 2
            and all(x["status"] == "accepted" for x in decisions[:-1])
            and gate["decision"] == "block" and gate["stage"] == "equipment" and gate["phase"] == "post"
            and gate["agent"] == "equipment_agent" and gate["run_id"] == state.run_id
            and gate["experiment_id"] == state.experiment_id and gate["loop_id"] == state.loop_count
            and gate["reason_code"] == code and all(a["severity"] in ("blocking", "warning") for a in gate["alarms"])
            and [(a["reason_code"], a["source_path"], a["message"]) for a in gate["alarms"]
                 if a["severity"] == "blocking"] == [
                (code, "payload", code),
                (d["failure_code"], f"payload.equipment_report.llm_workflow_review.decisions[{len(decisions)-1}]",
                 d["error"])], "not an isolated terminal decision hold")
    return gate_id


def _budget_gate(state):
    m = state.run_metadata
    gate = m["guardian_gates"][-1]
    pressure = cr.GuardianAgent._resolve_graph_gate_pressure(state)
    require(pressure["active_gate_count"] == 1 and not pressure["active_incident_count"]
            and pressure["active_gates"][0]["gate_id"] == gate["gate_id"]
            and gate["decision"] == "block" and gate["stage"] == "equipment" and gate["phase"] == "post"
            and gate["reason_code"] == "MISSING_REQUIRED_INPUT" and gate["agent"] == "equipment_agent"
            and gate["run_id"] == state.run_id and gate["experiment_id"] == state.experiment_id
            and gate["loop_id"] == state.loop_count
            and not any(qc.is_active(row) for row in m.get("hardware_alerts", []))
            and all(a["severity"] in ("blocking", "warning") for a in gate["alarms"])
            and [(a["reason_code"], a["source_path"], a["message"]) for a in gate["alarms"]
                 if a["severity"] == "blocking"] == [
                ("MISSING_REQUIRED_INPUT", "payload", "EQUIPMENT_WORKFLOW_REVIEW_REQUIRED"),
                ("MISSING_REQUIRED_INPUT", "payload.equipment_report.llm_workflow_review.decisions[1]", BUDGET_ERROR)],
            "not an isolated pre-inference budget hold")
    return gate["gate_id"]


def _verify_workcell(state, run, memory, workflow, prior):
    m = state.run_metadata
    key, _ = cr._identity(state)
    rows = [r for line in (run / "workcell.jsonl").read_text().splitlines()
            if (r := cr.json.loads(line))["operation"] in ("measure", "remove")]
    with cr.Workcell(memory).transaction() as db:
        steps = {tuple(row) for row in db.execute(
            "SELECT id,operation,status,session FROM cell_steps WHERE owner=? AND operation!='transfer'", (key,))}
        held = sorted(row[0] for row in db.execute("SELECT resource FROM cell_owners WHERE owner=?", (key,)))
    require([r["status"] for r in rows] == ["running", "unknown"] * 3
            and all(matches(state, r) and r["operation"] == "measure" for r in rows)
            and all(a["id"] == b["id"] for a, b in zip(rows[::2], rows[1::2]))
            and rows[-1] == m["workcell"] and held == m["terminal_review"]["resources"]
            and steps == {(rows[0]["id"], "measure", "superseded", m["qm_pointer_review"]["proof"]["workflow"]),
                          (rows[2]["id"], "measure", "superseded", prior["workflow"]),
                          (rows[4]["id"], "measure", "unknown", workflow)}, "workcell changed")


def verify(snapshot, plan, root, memory, rid, flow):
    run = run_directory(root, rid, exact_child=True)
    folder = run / "recovery"
    state = OrchestratorState.model_validate(deepcopy(snapshot["state"]))
    idle(state)
    m = state.run_metadata
    spec = state.current_experiment_spec
    trial = spec["qm100t_trial"]
    profile = trial["profile_id"]
    clear = m["utm_clear_execution"]
    require(state.mode == Mode.LIVE and state.run_id == rid and state.stage == Stage.GUARDIAN and state.is_paused
            and not snapshot["is_running"] and not plan.get("is_planning_busy") and not (folder / "qm_result.claim").exists()
            and not any(m.get(k) for k in ("qm_result_review", "approval_blocked_stage", "active_safety_sources",
                "operator_followup_queue", "equipment_terminal_review_retry", "equipment_selection_retry",
                "orchestrator_pending_handoff"))
            and matches(state, clear) and clear["state"] == "error" and clear["success"] is False
            and clear["failure_code"] == "UTM_CLEAR_HANDOFF_PREREQUISITES_MISSING"
            and cr.planned_trial(state, spec, trial) == trial and cr.flow_digest(flow) == trial["flow_digest"]
            and Path(plan["transcript_path"]).resolve().parent == cr._transcript_folder(root, rid, snapshot["state"], plan),
            "not the held trial")
    cr.check_flow(flow)
    from app import qm_receipts
    native = not m.get("equipment_explicit_restart")
    extra = {}
    payload = m["equipment_agent_payload"]
    workflow = payload["equipment_workflow_execution_id"]
    if native:
        require(not any(m.get(k) for k in ("qm_collection_review", "equipment_tail_recovery",
                "orchestrator_waiting_entry", "specimen_pipeline", "mtc_clear_execution", "fixture_release"))
                and not spec.get("dry_run") and m["guardian_recovery_wait"]["status"] == "waiting"
                and matches(state, m["guardian_recovery_wait"]) and qm_receipts.registered_flow(state) == flow,
                "not an uninterrupted completed trial")
        gate = _result_gate(state)
        held, tickets = qm_receipts.measurement(state, run, memory, workflow)
        attempt = qm_receipts.attempt_for(run, state, tickets[-1])
        require(list(attempt.parent.glob("attempt-*")) == [attempt], "unresolved earlier Equipment attempt")
        extra = dict(resources=held, mass=cr.transfer_mass.require(state, memory)["sha256"])
        sequence = f"stacked-loop-{state.loop_count}"
        restart = None
        linked = []
    else:
        previous = read(folder / "qm_collection.json")
        claim = read(folder / "qm_collection.claim")
        prior = claim["proof"]
        review = m["qm_collection_review"]
        restart = m["equipment_explicit_restart"]
        require(previous["digest"] == cr._digest(previous["body"])
                and previous["body"]["snapshot"]["state"]["current_experiment_spec"] == spec
                and claim["run_id"] == rid and matches(state, prior) and prior["trial"] == trial
                and all(prior[k] == v for k, v in previous["body"]["proof"].items())
                and review["status"] == "returned" and review["decision"] == "equipment_review_required"
                and prior["attempt_id"] == review["attempt_id"] == restart["attempt_id"]
                and matches(state, restart) and restart["kind"] == "qm_collection_only"
                and prior["workflow"] == restart["source_execution_id"] and restart["requested_by"] == "operator"
                and cr.transfer_mass.require(state, memory)["sha256"] == m["compression_review"]["proof"]["mass"],
                "original collection or mass changed")
        agent = run / f"runtime/loops/loop-{state.loop_count+1:06d}/equipment_agent"
        attempt = agent / "attempt-000003"
        require(sorted(agent.glob("attempt-*")) == [agent / f"attempt-{i:06d}" for i in (1, 2, 3)], "later attempt")
        sequence = f"stacked-loop-{state.loop_count}-restart-" + prior["attempt_id"]
        gate = _budget_gate(state)
        linked = [folder / "qm_collection.claim", folder / "qm_collection.json"]
        _verify_workcell(state, run, memory, workflow, prior)
    archived = read(attempt / "result.json")
    rt = memory / "equipment_runtime"
    owner = qc.EquipmentRuntimeService(rt / "workflow_decisions").get(workflow)
    cp = owner["checkpoint"]
    candidate = completed_candidate(owner, flow, state)
    execution = candidate.data["equipment_skill_flow_execution"]
    last = snapshot["equipment_runtime"]["execution"]
    require(owner["lifecycle"] == "ESCALATED" and owner["workflow_result"]["success"] is False
            and owner["identity"] == dict(run_id=rid, experiment_id=state.experiment_id, specimen_id=spec["specimen_id"],
                sequence_id=sequence)
            and owner["metadata"]["runtime_mode"] == "live" and owner["metadata"]["profile_id"] == profile
            and cp["workflow_execution_id"] == workflow and cp["flow_execution_id"] == execution["flow_execution_id"]
            and cp["transitions"] == execution["transitions"] and cp["next_index"] == len(ORDER)
            and execution == read(rt / "equipment_skill_flow_latest" / (profile + ".json"))
            and execution["status"] == "completed" and execution["terminal"] == "__complete__"
            and last == qc.EquipmentRuntimeService(rt).get(last["execution_id"]) and last["lifecycle"] == "COMPLETED"
            and last["identity"]["run_id"] == rid and last["identity"]["sequence_id"] == "qm-cycle-" + ORDER[-1]
            and archived["status"] == "failed", "incomplete terminal evidence")
    for data in (payload, archived["data"], owner["workflow_result"]["data"]):
        decisions = data["equipment_decisions"]
        d = decisions[-1]
        require(data["equipment_workflow_execution_id"] == workflow
                and all(data[k] == candidate.data[k] for k in ("equipment_skill_flow_execution", "equipment_result", "raw_data_export"))
                and (not native or _decision_receipts(decisions) == _decision_receipts(payload["equipment_decisions"]))
                and ((native and decisions[0]["phase"] == "select" and decisions[0]["llm_used"] is True
                      and decisions[0]["request"]["tool"] == "execute_stacked_workflow")
                     or (not native and len(decisions) == 2 and d["phase"] == "terminal_review" and d["error"] == BUDGET_ERROR
                         and d["llm_used"] is False and d["response_attempts"] == [] and d["request"] is None
                         and d["status"] == "review_required" and d["scope_valid"] is True)), "different review failure")
    result = candidate.data["equipment_result"]
    export = candidate.data["raw_data_export"]
    artifact, = [a for a in result["output_artifacts"] if a["kind"] == "utm_csv"]
    path = Path(export["path"])
    if native:
        from app.qm_disposal import _handoff
        _handoff(state, candidate.data)
        require(path.resolve() == path and path.is_relative_to(Path(root).parent / "artifacts") and path.suffix == ".csv"
                and qc.EquipmentRuntimeService(rt).latest(run_id=rid) == last, "original measurement no longer current")
        prior = qm_receipts.receipts(state, memory, attempt, workflow, execution, export, last)
        extra["receipts"] = prior["receipts"]
    require(result == m["equipment_result"] and result["status"] == "verified_complete" and result["ok"] is True
            and matches(state, export) and export["validated"] is True and str(path) == result["result_file"]
            and export["sha256"] == artifact["sha256"] == artifact["remote_sha256"] == cr.digest(path)
            and path.stat().st_size == prior["found"]["file"]["size_bytes"]
            and all(a["run_id"] == rid and a["specimen_id"] == spec["specimen_id"] and
                    a["sample_no"] == "0" and a["test_no"] == trial["test_no"]
                    for a in (artifact, result["data_acquisition"])), "mismatched CSV evidence")
    files = [*cr.paths(run, plan), *linked,
             attempt / "result.json", attempt / "manifest.json", attempt / "events.jsonl"]
    return state, dict(**scope(state), trial=trial, workflow=workflow, worker=prior["worker"], restart=deepcopy(restart),
                       clear=deepcopy(clear), csv_sha256=export["sha256"], gate=gate, found=prior["found"], **extra,
                       bridge_url=prior["bridge_url"], files=[cr.digest(f) for f in files], owner_hash=canonical_sha256(owner))

def save(snapshot,plan,root,memory,rid,flow):
    if "equipment_runtime" not in snapshot:
        last = qc.EquipmentRuntimeService(memory / "equipment_runtime").latest(run_id=rid)
        snapshot = dict(snapshot, equipment_runtime=dict(execution=last))
    _,proof=verify(snapshot,plan,root,memory,rid,flow)
    schema = "qm_result.v2" if proof["restart"] is None else "qm_result.v1"
    body=dict(schema=schema,snapshot=snapshot,plan=plan,flow=flow,proof=proof)
    claim_recovery(run_directory(root,rid,exact_child=True),'qm_result.json',dict(body=body,digest=cr._digest(body)))
    return proof


def load(root,memory,rid):
    f=run_directory(root,rid,exact_child=True)/'recovery/qm_result.json'
    require(f.resolve()==f and stat.S_IMODE(f.stat().st_mode)==0o600,'private checkpoint required')
    env=read(f)
    body=env['body']
    schema = "qm_result.v2" if body["proof"]["restart"] is None else "qm_result.v1"
    require(body['schema']==schema and env['digest']==cr._digest(body),'invalid checkpoint')
    state,proof=verify(body['snapshot'],body['plan'],root,memory,rid,body['flow'])
    require(proof==body['proof'],'evidence changed')
    return state,body['plan'],proof


async def restore(c,rid):
    inactive(c)
    require(c._state.stage==Stage.IDLE,'fresh controller required')
    state,plan,proof=load(c._deps.run_root,c._deps.agent_context.paths.memory_root,rid)
    # Restoring a held result is a local read, independent of device readiness.
    robot = (dict(robot_motion_authorized=False, status="not_checked") if proof["restart"] is None
             else await qc.verify_stationary_workflow(state.run_metadata["mtc_execution"]))
    inactive(c)
    require(c._state.stage==Stage.IDLE,'controller changed')
    cr.install_session(c,state,plan)
    return dict(ok=True,status='held',run_id=rid,test_no=proof['trial']['test_no'],
                source_execution_id=proof['workflow'],actuation_performed=False,robot=robot)


def _check_scope(state, flow, ctx, proof):
    from agents.equipment.agent import LabEquipmentAgent
    from agents.equipment.workflow import _describe, _digest, _scope, explicit_restart_suffix
    check = state.model_copy(deep=True)
    check.stage = Stage.EQUIPMENT
    store = qc.EquipmentRuntimeService(ctx.paths.memory_root / "equipment_runtime/workflow_decisions")
    record = store.get(proof["workflow"])
    expected = f"stacked-loop-{state.loop_count}" + explicit_restart_suffix(check, store)
    description = _describe(LabEquipmentAgent(), check, flow, ctx=ctx)
    require(record["identity"]["sequence_id"] == expected and canonical_sha256(record) == proof["owner_hash"]
            and record["metadata"]["scope_digest"] == _digest([_scope(check), description]),
            "decision context or skill package changed")


def _accepted(memory, proof):
    record = qc.EquipmentRuntimeService(memory / "equipment_runtime/workflow_decisions").get(proof["workflow"])
    data = record["workflow_result"]["data"]
    review = data["equipment_report"]["llm_workflow_review"]
    decisions = review["decisions"]
    return (record["lifecycle"] == "COMPLETED" and record["workflow_result"]["success"] is True
            and review["accepted"] is True and review["execution_id"] == proof["workflow"]
            and data["raw_data_export"]["sha256"] == proof["csv_sha256"]
            and cr.digest(data["raw_data_export"]["path"]) == proof["csv_sha256"]
            and bool(decisions) and decisions[-1]["llm_used"] is True
            and decisions[-1]["phase"] == "terminal_review"
            and (decisions[-1].get("request") or {}).get("tool") == "accept_workflow_result")


async def start(c, rid, req, services):
    from agents.equipment.qm_result_review import admitted
    inactive(c)
    root = c._deps.run_root
    ctx = c._deps.agent_context
    state = c._state
    saved, _, proof = load(root, ctx.paths.memory_root, rid)
    trial = proof["trial"]
    require(state == saved and not qc.execution_approval_hold(c) and req.confirm_review_only is True
            and req.test_no == trial["test_no"] and req.source_execution_id == proof["workflow"]
            and req.specimen_id == proof["specimen_id"] and req.flow_digest == trial["flow_digest"]
            and req.csv_sha256 == proof["csv_sha256"]
            and not c._is_planning_test_spec(state.current_experiment_spec), "exact result-only request required")
    c._run_owner_catalog()
    tools = c._execution_module_configs["equipment"]["tools"]
    require("equipment.pyautogui.screenshot" in tools and "equipment.pyautogui.screenshot" in ctx.tools.list_tools()
            and sorted(tools) == sorted(state.run_metadata["module_runtime"]["equipment"]["tools"]),
            "changed module tools")
    profile = trial["profile_id"]
    flow = services._equipment_skill_flow_payload(profile, requested_run_id=rid)
    require(flow["workspace_settings"]["execution_mode"] == "skill_flow"
            and flow["execution"] == state.run_metadata["equipment_agent_payload"]["equipment_skill_flow_execution"]
            and cr.flow_digest(flow["flow"]) == trial["flow_digest"], "changed flow")
    _check_scope(state, flow["flow"], ctx, proof)
    robot = await qc.verify_stationary_workflow(saved.run_metadata["mtc_execution"])
    task_doc = None
    if proof["restart"] is None:
        from app.qm_disposal import _check_task, saved_runs
        task = saved.current_experiment_spec["removal"]
        task_doc = await saved_runs._request("GET", "/tasks/" + task["task_id"], "physical")
        _check_task(task_doc, task)
    await asyncio.to_thread(qc.check_file, services._equipment_bridge_for_profile(profile), proof)
    if rejection := await c._plc_service_start_rejection():
        return rejection
    inactive(c)
    require(c._state is state and state == saved and not qc.execution_approval_hold(c)
            and (_result_gate(saved) if proof["restart"] is None else _budget_gate(saved)) == proof["gate"],
            "held state changed")
    fresh, _, checked = load(root, ctx.paths.memory_root, rid)
    require(fresh == saved and checked == proof, "receipts changed during checks")
    now = datetime.now(timezone.utc).isoformat()
    proof.update(robot=robot, attempt_id=uuid4().hex)
    m = saved.run_metadata
    gate, = [g for g in m["guardian_gates"] if g["gate_id"] == proof["gate"]]
    gate["audit_log"].update(
        lifecycle="resolved", resolved_by=proof["attempt_id"], resolved_at=now,
        resolution="terminal_contract_corrected_for_read_only_recheck",
        resolution_evidence=dict(source_execution_id=proof["workflow"], csv_sha256=proof["csv_sha256"],
                                 test_no=trial["test_no"], actuation_performed=False))
    pressure = cr.GuardianAgent._resolve_graph_gate_pressure(saved)
    require(pressure["status"] != "fail" and not pressure["active_gate_count"] and not pressure["active_incident_count"],
            "remaining Guardian hold")
    if proof["restart"] is None:
        m["guardian_recovery_wait"].update(status="reviewing", review_id=proof["attempt_id"])
    m["equipment_terminal_review_retry"] = proof["workflow"]
    m["qm_result_review"] = dict(status="claimed", confirmed_at=now, attempt_id=proof["attempt_id"],
                                 workflow=proof["workflow"], csv_sha256=proof["csv_sha256"], robot=robot,
                                 actuation_performed=False)
    claim_recovery(run_directory(root, rid, exact_child=True), "qm_result.claim",
                   dict(run_id=rid, confirmed_at=now, operator=req.model_dump(), proof=proof, removal=task_doc))
    state.run_metadata = m
    review = state.run_metadata["qm_result_review"]

    async def continuation():
        try:
            idle(state)
            require(c._state is state and state.stage == Stage.GUARDIAN and state.is_paused
                    and not c._active_safety_sources() and not qc._guardian_resume_hold(c)
                    and state.current_experiment_spec == saved.current_experiment_spec, "hold changed")
            spec = deepcopy(state.current_experiment_spec)
            review["status"] = "submitted"
            state.is_paused = False
            with admitted(state, proof):
                result = await c._run_planning_loop_tail(
                    spec, cycle_index=state.loop_count + 1, total_cycles=c._planning_cycle_limit(spec),
                    resume_stage=Stage.EQUIPMENT, pause_after_equipment=True)
            review["decision"] = result["decision"]
            review["model_accepted"] = _accepted(ctx.paths.memory_root, proof)
            clear = state.run_metadata.get("utm_clear_execution")
            if proof["restart"] is None and review["model_accepted"]:
                require(state.stage == Stage.MANIPULATION and state.is_paused and result["decision"] == "paused_after_equipment"
                        and review.get("prior_clearance") == proof["clear"] and matches(state, clear)
                        and clear["session_id"] == proof["clear"]["session_id"] and clear["state"] == "requested"
                        and not state.run_metadata.get("mtc_clear_execution"), "missing removal hold")
                state.run_metadata["guardian_recovery_wait"]["status"] = "reviewed"
            else:
                require(clear == proof["clear"], "clearance hold changed")
        except Exception as exc:
            review["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            if c._state is state:
                state.is_paused = True
                if state.run_metadata.get("equipment_terminal_review_retry") == proof["workflow"]:
                    state.run_metadata.pop("equipment_terminal_review_retry")
                review["status"] = "returned"
                await c._emit_control_event("qm_result.returned", "QM result review returned. Removal remains on hold.",
                    dict(run_id=rid, decision=review.get("decision"), model_accepted=review.get("model_accepted"),
                         error=review.get("error")))
    c._set_planning_handoff_task(asyncio.create_task(continuation()))
    return dict(ok=True, status="review_only", run_id=rid, test_no=req.test_no, pause_after_equipment=True)
