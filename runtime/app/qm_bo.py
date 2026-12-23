"""Restore the Knowledge-to-BO handoff. Never start a new cycle on restore."""
import asyncio
from pathlib import Path
import stat

from app import compression_recovery as cr, qm_analysis
from app.run_recovery import claim_recovery, run_directory
from orchestrator.runtime_payload import compact_runtime_payload
from orchestrator.state import Mode, OrchestratorState, Stage


def require(valid):
    if not valid:
        raise ValueError("BO requires a pending, verified Knowledge handoff from the same live cycle.")


def _check(snapshot, plan, root, rid):
    run = run_directory(root, rid, exact_child=True)
    folder = run / "recovery"
    s = OrchestratorState.model_validate(snapshot["state"])
    cr.idle(s)
    m = s.run_metadata
    require(s.mode == Mode.LIVE and s.stage == Stage.BO and s.run_id == rid and s.is_paused
            and not snapshot["is_running"] and not plan["is_planning_busy"]
            and not folder.is_symlink() and not (folder / "qm_bo.claim").exists()
            and not any(m.get(k) for k in ("active_safety_sources", "approval_blocked_stage", "qm_bo",
                "orchestrator_pending_handoff", "orchestrator_waiting_entry", "specimen_pipeline")))
    transcript = Path(plan["transcript_path"])
    require(transcript.name == "live_planning_transcript.jsonl"
            and transcript.resolve().parent == cr._transcript_folder(root, rid, snapshot["state"], plan))
    prior, claim = folder / "qm_knowledge.json", folder / "qm_knowledge.claim"
    envelope = cr.read(prior)
    body = envelope["body"]
    require(body["schema"] == "qm_knowledge.v1" and envelope["digest"] == cr._digest(body))
    before = body["snapshot"]["state"]
    require(all(before[k] == snapshot["state"][k] for k in (
        "run_id", "experiment_id", "loop_count", "current_experiment_spec", "current_experiment_objective", "active_goal"))
        and all(before["run_metadata"][k] == m[k] for k in (
        "planning_cycle_contract", "equipment_handoff", "equipment_result", "fixture_release", "utm_clear_execution")))
    handoff = m["equipment_handoff"]
    raw = Path(handoff["path"])
    require(cr.read(claim) == dict(run_id=rid, loop_id=s.loop_count, sha256=handoff["sha256"])
            and raw.resolve() == raw and raw.is_relative_to(run.parent.parent / "artifacts")
            and raw.suffix.lower() == ".csv" and cr.digest(raw) == handoff["sha256"])
    loop = run / "runtime/loops" / f"loop-{s.loop_count + 1:06d}"
    bo = s.agent_status.get("bo_agent")
    require(not (bo and bo.loop_id == s.loop_count) and not any((loop / "bo_agent").glob("attempt-*")))
    agent = s.agent_status["knowledge_agent"]
    incoming, gate, review = m["orchestrator_incoming_handoff"], m["guardian_gates"][-1], m["qm_knowledge"]
    require(agent.success is True and agent.run_id == rid and agent.loop_id == s.loop_count
            and review["status"] == "returned" and review["decision"] == "knowledge_completed" and not review.get("error")
            and incoming["stage"] == "bo" and incoming["run_id"] == rid and incoming["loop"] == s.loop_count
            and gate["run_id"] == rid and gate["experiment_id"] == s.experiment_id and gate["loop_id"] == s.loop_count
            and gate["stage"] == "knowledge" and gate["phase"] == "post" and gate["ok_for_next_stage"] is True
            and gate["decision"] in {"allow", "allow_with_warning"} and gate == m["knowledge_agent_payload"]["guardian_gate"]
            and cr.GuardianAgent._resolve_graph_gate_pressure(s)["status"] != "fail")
    attempt, = (loop / "knowledge_agent").glob("attempt-*")
    result = attempt / "result.json"
    record = cr.read(result)
    evidence = run / "knowledge/experiment_knowledge_record.json"
    experiment = cr.read(evidence)
    data = record["data"]
    paths = [prior, claim, result, evidence, *cr.paths(run, plan)]
    require(record["status"] == "completed" and data["knowledge"]["decision"]["status"] == "accepted"
            and experiment["run_id"] == rid and experiment["experiment_id"] == s.experiment_id
            and experiment["record_id"] == data["knowledge_context"]["record_id"])
    if m.get("knowledge_quality_review"):
        revision = run / "knowledge/quality_review_v2"
        sidecar = revision / "result.json"
        updated = cr.read(sidecar)
        require(updated["original_sha256"] == cr.digest(result) and updated["gate"] == gate
                and updated["data"]["knowledge"]["decision"] == data["knowledge"]["decision"]
                and updated["data"]["knowledge_context"]["record_id"] == experiment["record_id"]
                and updated["original_gate"] == m["knowledge_quality_review"]["original_gate"])
        data = updated["data"]
        paths.extend((sidecar, revision / "knowledge_report.json", revision / "agent_performance_records.json"))
    analysis = Path(s.latest_analysis["analysis_artifacts"]["analysis_report"])
    require(analysis.is_relative_to(run / "analysis") and analysis.resolve() == analysis)
    original = cr.read(analysis)
    require(all(s.latest_analysis[k] == v for k, v in compact_runtime_payload(original).items())
            and original["source"]["fingerprint"]["sha256"] == handoff["sha256"]
            and all(m["knowledge_agent_payload"][k] == v for k, v in compact_runtime_payload(data).items())
            and m["knowledge"] == compact_runtime_payload(data["knowledge"])
            and m["last_stage_payload"] == dict(stage="knowledge", data=m["knowledge_agent_payload"]))
    paths.append(analysis)
    require(all(path.resolve() == path for path in paths))
    return s, [cr.digest(path) for path in paths]


def save(snapshot, plan, root, rid):
    _, files = _check(snapshot, plan, root, rid)
    body = dict(schema="qm_bo.v1", snapshot=snapshot, plan=plan, files=files)
    claim_recovery(run_directory(root, rid, exact_child=True), "qm_bo.json",
                   dict(body=body, digest=cr._digest(body)))


def load(root, memory, rid):
    path = run_directory(root, rid, exact_child=True) / "recovery/qm_bo.json"
    require(path.resolve() == path and stat.S_IMODE(path.stat().st_mode) == 0o600)
    envelope = cr.read(path)
    body = envelope["body"]
    require(body["schema"] == "qm_bo.v1" and envelope["digest"] == cr._digest(body))
    state, files = _check(body["snapshot"], body["plan"], root, rid)
    require(files == body["files"])
    return state, body["plan"]


async def restore(c, rid):
    cr.inactive(c)
    require(c._state.stage == Stage.IDLE)
    state, plan = await asyncio.to_thread(load, c._deps.run_root, None, rid)
    cr.inactive(c)
    require(c._state.stage == Stage.IDLE)
    cr.install_session(c, state, plan)
    return dict(ok=True, status="held", run_id=rid, actuation_performed=False)


async def resume(c):
    return await qm_analysis.resume_postprocessing(c, Stage.BO, load)
