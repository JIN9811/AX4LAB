"""Single-use Knowledge handoff from a completed, archived live QM analysis."""
import asyncio
from pathlib import Path
import stat

from app import compression_recovery as cr, qm_analysis
from app.run_recovery import claim_recovery, run_directory
from orchestrator.runtime_payload import compact_runtime_payload
from orchestrator.state import Mode, OrchestratorState, Stage


def require(valid):
    if not valid:
        raise ValueError("Knowledge requires the original verified Analysis result and pending handoff.")


def _check(snapshot, plan, root, rid):
    run = run_directory(root, rid, exact_child=True)
    folder = run / "recovery"
    state = OrchestratorState.model_validate(snapshot["state"])
    cr.idle(state)
    m, spec = state.run_metadata, state.current_experiment_spec
    require(state.mode == Mode.LIVE and state.run_id == rid and state.stage == Stage.KNOWLEDGE
            and state.is_paused and not snapshot["is_running"] and not plan["is_planning_busy"]
            and not spec.get("dry_run") and not folder.is_symlink() and not (folder / "qm_knowledge.claim").exists()
            and not any(m.get(k) for k in ("active_safety_sources", "approval_blocked_stage", "qm_knowledge",
                "orchestrator_pending_handoff", "orchestrator_waiting_entry", "specimen_pipeline")))
    transcript = Path(plan["transcript_path"])
    require(transcript.name == "live_planning_transcript.jsonl"
            and transcript.resolve().parent == cr._transcript_folder(root, rid, snapshot["state"], plan))
    prior = folder / "qm_analysis.json"
    envelope = cr.read(prior)
    body = envelope["body"]
    require(body["schema"] == "qm_analysis.v1" and envelope["digest"] == cr._digest(body))
    before = body["snapshot"]["state"]
    require(all(before[k] == snapshot["state"][k] for k in (
        "run_id", "experiment_id", "loop_count", "current_experiment_spec", "current_experiment_objective", "active_goal"))
        and all(before["run_metadata"][k] == m[k] for k in (
        "planning_cycle_contract", "equipment_handoff", "equipment_result", "fixture_release", "utm_clear_execution")))
    claim = folder / "qm_analysis.claim"
    handoff = m["equipment_handoff"]
    raw = Path(handoff["path"])
    require(cr.read(claim) == dict(run_id=rid, loop_id=state.loop_count, sha256=handoff["sha256"])
            and raw.resolve() == raw and raw.is_relative_to(run.parent.parent / "artifacts")
            and raw.suffix.lower() == ".csv" and cr.digest(raw) == handoff["sha256"])
    loop = run / "runtime/loops" / f"loop-{state.loop_count + 1:06d}"
    for name in ("knowledge_agent", "bo_agent"):
        owner = state.agent_status.get(name)
        require(not (owner and owner.loop_id == state.loop_count) and not any((loop / name).glob("attempt-*")))
    agent = state.agent_status["analysis_agent"]
    incoming, gate = m["orchestrator_incoming_handoff"], m["guardian_gates"][-1]
    require(agent.success is True and agent.run_id == rid and agent.loop_id == state.loop_count
            and m["qm_analysis"] == {"status": "returned", "decision": "analysis_completed"}
            and incoming["stage"] == "knowledge" and incoming["run_id"] == rid and incoming["loop"] == state.loop_count
            and gate["run_id"] == rid and gate["experiment_id"] == state.experiment_id and gate["loop_id"] == state.loop_count
            and gate["stage"] == "analysis" and gate["phase"] == "post" and gate["ok_for_next_stage"] is True
            and gate["decision"] in {"allow", "allow_with_warning"} and gate == m["analysis_agent_payload"]["guardian_gate"]
            and cr.GuardianAgent._resolve_graph_gate_pressure(state)["status"] != "fail")
    attempt, = (loop / "analysis_agent").glob("attempt-*")
    result = attempt / "result.json"
    record = cr.read(result)
    data = compact_runtime_payload(record["data"])
    analysis = data["analysis"]
    source = analysis["source"]["fingerprint"]
    require(record["status"] == "completed" and analysis["ok"] is True
            and source["path"] == str(raw) and source["sha256"] == handoff["sha256"]
            and all(m["analysis_agent_payload"][k] == v for k, v in data.items())
            and all(state.latest_analysis[k] == v for k, v in analysis.items())
            and state.experiment_evaluations[-1] == data["experiment_evaluation"]
            and m["analysis_handoff_packet"] == data["handoff_packet"] == m["handoff_packets"][-1]["packet"]
            and m["last_stage_payload"] == dict(stage="analysis", data=m["analysis_agent_payload"]))
    paths = [prior, claim, result, *cr.paths(run, plan)]
    require(all(path.resolve() == path for path in paths))
    return state, [cr.digest(path) for path in paths]


def save(snapshot, plan, root, rid):
    _, files = _check(snapshot, plan, root, rid)
    body = dict(schema="qm_knowledge.v1", snapshot=snapshot, plan=plan, files=files)
    claim_recovery(run_directory(root, rid, exact_child=True), "qm_knowledge.json",
                   dict(body=body, digest=cr._digest(body)))


def load(root, memory, rid):
    path = run_directory(root, rid, exact_child=True) / "recovery/qm_knowledge.json"
    require(path.resolve() == path and stat.S_IMODE(path.stat().st_mode) == 0o600)
    envelope = cr.read(path)
    body = envelope["body"]
    require(body["schema"] == "qm_knowledge.v1" and envelope["digest"] == cr._digest(body))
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
    return await qm_analysis.resume_postprocessing(c, Stage.KNOWLEDGE, load)
