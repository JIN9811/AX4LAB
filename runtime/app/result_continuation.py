"""Durable, operator-selected continuation of an admitted run's final result owners."""
from __future__ import annotations

import asyncio
from dataclasses import replace
import json
import logging
import os
from pathlib import Path
import stat
import tempfile

from app.run_recovery import claim_recovery, run_directory
from orchestrator.approval_binding import fingerprint, graph_config_digest
from orchestrator.cycle_progress import is_final_review, planned_cycles
from orchestrator.result_evidence import attempts, checksum, loop_path, require, verify
from orchestrator.state import Mode, OrchestratorState, Stage

log = logging.getLogger(__name__)
STAGES = ("analysis", "knowledge", "bo", "guardian")
SCHEMA = "result_continuation.v1"
KEY = "result_continuation"


def _graph(controller, state, *, live):
    from graphs.review_catalog import module_snapshot
    from agents.core.orchestrator.capabilities import OwnerCatalog
    if live:
        catalog = controller._run_owner_catalog()
        modules = controller._execution_module_configs
    else:
        graph = controller._active_graph_config()
        require(graph is not None, "the admitted graph")
        root = controller._active_graph_module_root()
        modules = module_snapshot(root / "modules", graph)
        catalog = OwnerCatalog(controller._deps.agent_registry, graph, graph_root=root).snapshot(module_configs=modules)
    route = catalog.plan_inputs(state, start=state.stage)["route_override"]
    remaining = STAGES[STAGES.index(state.stage.value):]
    require(tuple(step["stage"] for step in route) == remaining
            and all(step["agent"] == step["stage"] + "_agent" for step in route),
            "a result-only route with the admitted owners")
    return fingerprint([graph_config_digest(catalog.graph_config), modules])


def _boundary(state, previous, stage):
    from agents.core.guardian.agent import GuardianAgent
    m = state.run_metadata
    require(state.mode == Mode.LIVE and is_final_review(state) and state.stage.value == stage
            and not state.current_experiment_spec.get("dry_run") and state.fault_injection.get("fault") in (None, "", "none")
            and not (state.stop_requested or state.emergency_stop_requested or state.safe_stop_requested)
            and not any(m.get(k) for k in ("approval_blocked_stage", "active_safety_sources", "specimen_pipeline",
                    "orchestrator_pending_handoff", "orchestrator_waiting_entry", "pending_operator_teleop_handoff"))
            and (m.get("guardian_recovery_wait") or {}).get("status") not in {"waiting", "pending"}
            and GuardianAgent._resolve_graph_gate_pressure(state)["status"] != "fail",
            "the final, unblocked Live result boundary")
    gate = m["guardian_gates"][-1]
    require(gate["run_id"] == state.run_id and gate["experiment_id"] == state.experiment_id
            and gate["loop_id"] == state.loop_count and gate["stage"] == previous
            and gate["phase"] == "post" and gate["ok_for_next_stage"] is True
            and gate["decision"] in {"allow", "allow_with_warning"}
            and gate == m[previous + "_agent_payload"]["guardian_gate"]
            and m["last_stage_payload"] == {"stage": previous, "data": m[previous + "_agent_payload"]},
            "the preceding owner's approved post-gate")
    if stage != "complete":
        incoming = m["orchestrator_incoming_handoff"]
        record = m["orchestrator_checkpoints"][incoming["key"]]
        payload = record["payload"]
        accepted = payload["guardian_context"]
        if previous == "knowledge" and m.get("knowledge_quality_review"):
            # A recorded diagnostics-only revision is checked against the
            # archived result and the new gate again in result_evidence.
            old = m["knowledge_quality_review"]["original_gate"]
            require(accepted["gate_id"] == old == gate["audit_log"]["quality_review"]["original_gate"]
                    and accepted["ok_for_next_stage"] is True and accepted["decision"] in {"allow", "allow_with_warning"}
                    and all(accepted[k] == gate[k] for k in ("run_id", "experiment_id", "loop_id", "stage", "phase"))
                    and any(g["gate_id"] == old and g["audit_log"].get("resolved_by") == gate["gate_id"]
                            for g in m["guardian_gates"]), "the reviewed handoff lineage")
        else:
            require(accepted == gate, "the matching handoff gate")
        require(incoming["run_id"] == state.run_id and incoming["loop"] == state.loop_count
                and incoming["stage"] == payload["next_stage"] == stage and record["status"] == "consumed"
                and payload["stage"] == previous,
                "the current admitted handoff")
    for approval in (m.get("runtime_approvals") or {}).values():
        if isinstance(approval, dict) and approval.get("source") == "module_gate":
            binding = approval.get("binding") or {}
            if (binding.get("run_id", state.run_id) == state.run_id
                    and binding.get("loop", state.loop_count) == state.loop_count):
                require(approval.get("status") == "approved", "resolved module approvals")


def _inputs(run, state, plan, completed, memory):
    transcript = Path(plan["transcript_path"])
    session = plan["planning_session_id"]
    folders = [run]
    if session and session == (state.run_metadata.get("experimental_setup_source") or {}).get("session_id"):
        folders.append(run_directory(run.parent, session, exact_child=True))
    require(transcript.parent in folders and transcript.name == "live_planning_transcript.jsonl",
            "the originating planning session")
    files = [transcript, run / "guardian_events.jsonl", run / "workcell.jsonl"]
    setup = transcript.parent / "experimental_setup.json"
    if session != state.run_id or setup.exists():
        require(setup.resolve() == setup and json.loads(setup.read_bytes())["session_id"] == session,
                "the matching experimental setup")
        files.append(setup)
    for future in set(STAGES) - set(completed) - {"guardian"}:
        name = future + "_agent"
        owner = state.agent_status.get(name)
        require(not (owner and owner.loop_id == state.loop_count)
                and not any((loop_path(run, state) / name).glob("attempt-*")), f"an unstarted {future} owner")
    return {"logs": {str(f.relative_to(run.parent)): checksum(f) for f in files},
            "attempts": attempts(run, state), "evidence": verify(state, run, completed, memory)}


def _write(run, body):
    """Replace one private cursor after all evidence is durable, without rewriting its sources."""
    folder = run / "recovery"
    require(folder.resolve() == folder, "the original recovery directory")
    folder.mkdir(exist_ok=True, mode=0o700)
    target = folder / "results.json"
    if target.exists():
        prior = _read(target)
        order = (*STAGES, "complete")
        require(order.index(prior["stage"]) < order.index(body["stage"])
                and prior["identity"] == body["identity"], "forward progress on the same specimen")
    with tempfile.NamedTemporaryFile(dir=folder, prefix=".results-", delete=False) as stream:
        path = Path(stream.name)
        try:
            stream.write(json.dumps({"body": body, "digest": fingerprint(body)}, separators=(",", ":"),
                                    allow_nan=False).encode())
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(path, target)
            for directory in (folder, run):
                fd = os.open(directory, os.O_DIRECTORY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
        finally:
            path.unlink(missing_ok=True)


def _read(path):
    require(path.is_file() and path.resolve() == path and stat.S_IMODE(path.stat().st_mode) == 0o600,
            "a private result checkpoint")
    envelope = json.loads(path.read_bytes())
    body = envelope["body"]
    require(body["schema"] == SCHEMA and envelope["digest"] == fingerprint(body)
            and body["identity"]["run_id"] == path.parent.parent.name, "an intact result checkpoint")
    return body


def _claim(path, version):
    return path.with_name(f"results-{version}.claim")


def available(path):
    body = _read(path)
    if body["stage"] not in STAGES or _claim(path, checksum(path)).exists():
        return False
    state = OrchestratorState.model_validate(body["state"])
    return attempts(path.parent.parent, state) == body["inputs"]["attempts"]


def _identity(state):
    return {"run_id": state.run_id, "experiment_id": state.experiment_id,
            "loop": state.loop_count, "specimen_id": state.current_experiment_spec["specimen_id"],
            "cycles": planned_cycles(state), "csv_sha256": state.run_metadata["equipment_handoff"]["sha256"]}


def _save(run, state, previous, plan, graph, memory):
    stage = state.stage.value
    _boundary(state, previous, stage)
    base = dict(schema=SCHEMA, stage=stage, identity=_identity(state))
    if stage == "complete":
        guardian = state.run_metadata["guardian_agent_payload"]["guardian"]
        require(guardian["decision"] == "continue"
                or (guardian["decision"] == "stop" and guardian.get("termination_kind") == "cycle_budget"),
                "the planned Guardian completion")
        completed = [p for p in STAGES[:-1] if state.agent_status.get(f"{p}_agent")
                     and state.agent_status[f"{p}_agent"].loop_id == state.loop_count]
        require(completed == list(STAGES[:-1]), "the completed result stages")
        evidence = verify(state, run, completed, memory)
        _write(run, dict(base, evidence=evidence, decision=guardian["decision"],
                         completed=completed, timestamp=state.run_metadata["guardian_gates"][-1]["created_at"]))
        return
    state.is_paused = True
    completed = STAGES[:STAGES.index(stage)]
    inputs = _inputs(run, state, plan, completed, memory)
    _write(run, dict(base, previous=previous, state=state.model_dump(mode="json"), plan=plan,
                     inputs=inputs, graph=graph))


async def after_transition(c, previous, *, cycle_index, total_cycles):
    """Best-effort persistence. A storage failure never re-enters the owner."""
    from app.saved_runs import ERRORS
    state = c._state
    if (state.mode != Mode.LIVE or state.is_paused or cycle_index != total_cycles
            or planned_cycles(state) != total_cycles or state.run_metadata.get("specimen_pipeline")
            or state.stage.value not in (*STAGES, "complete")
            or state.loop_count != (cycle_index if state.stage == Stage.COMPLETE else cycle_index - 1)
            or not state.run_metadata.get("fixture_release") or not state.run_metadata.get("equipment_handoff")):
        return
    expected = dict(zip((*STAGES, "complete"), ("vision", *STAGES)))
    if expected[state.stage.value] != previous.value:
        return
    try:
        run = run_directory(c._deps.run_root, state.run_id, exact_child=True)
        plan = dict(planning_session_id=c._planning_session_id, transcript_path=str(c._planning_transcript_path()))
        graph = _graph(c, state, live=True) if state.stage != Stage.COMPLETE else None
        snapshot = state.model_copy(deep=True, update={"loop_count": cycle_index - 1})
        snapshot.run_metadata.pop(KEY, None)
        await asyncio.to_thread(_save, run, snapshot, previous.value, plan, graph, c._deps.agent_context.paths.memory_root)
    except ERRORS as exc:
        log.warning("Result checkpoint unavailable for %s at %s (%s)", state.run_id, state.stage.value, exc)


def completion(root, rid):
    path = run_directory(root, rid, exact_child=True) / "recovery/results.json"
    body = _read(path)
    require(body["stage"] == "complete", "a terminal result")
    return {**body["identity"], **body["evidence"], "decision": body["decision"],
            "completed": body["completed"], "timestamp": body["timestamp"]}


def load(c, rid):
    run = run_directory(c._deps.run_root, rid, exact_child=True)
    path = run / "recovery/results.json"
    version = checksum(path)
    body = _read(path)
    stage = body["stage"]
    require(stage in STAGES and not _claim(path, version).exists(), "an unused handoff")
    state = OrchestratorState.model_validate(body["state"])
    require(state.is_paused and _identity(state) == body["identity"]
            and body["graph"] == _graph(c, state, live=False), "the same approved graph and module versions")
    _boundary(state, body["previous"], stage)
    require(_inputs(run, state, body["plan"], STAGES[:STAGES.index(stage)],
                    c._deps.agent_context.paths.memory_root) == body["inputs"]
            and checksum(path) == version and not _claim(path, version).exists(), "unchanged receipts and owner attempts")
    state.run_metadata[KEY] = {"version": version, "stage": stage, "graph": body["graph"]}
    return state, body["plan"]


async def _perform(c, s, saved, token):
    from app.run_recovery import FinalReviewTools
    from app.resume_routing import _guardian_resume_hold
    rid = s.run_id
    context = c._deps.agent_context
    done = False
    outcome = dict(stage=token["stage"], version=token["version"])
    try:
        require(c._state is s and s == saved and not c._active_safety_sources() and not _guardian_resume_hold(c),
                "an unchanged result boundary")
        c._deps.agent_context = replace(context, tools=FinalReviewTools(context.tools))
        s.is_paused = False
        total = planned_cycles(s)
        result = await c._run_planning_loop_tail(
            s.current_experiment_spec, cycle_index=s.loop_count + 1, total_cycles=total, resume_stage=s.stage)
        done = bool(result.get("ok") and not s.is_paused and s.stage == Stage.COMPLETE
                    and s.loop_count == total and (result["decision"] == "continue"
                                                or result.get("planned_final_stop") is True))
        outcome["decision"] = result["decision"]
    except Exception as exc:
        outcome["error"] = f"{type(exc).__name__}: {exc}"
        log.exception("Result continuation failed for %s", rid)
    finally:
        c._deps.agent_context = context
        if c._state is s:
            s.is_paused = not done
            outcome["completed"] = done
            await c._emit_control_event("results.returned", "Result continuation returned.", outcome)


async def after_disposal(c, session):
    """Continue a verified final removal within the same admitted handoff task."""
    from app.qm_disposal import finished
    from app.resume_routing import _guardian_resume_hold

    s = c._state
    review = s.run_metadata["qm_disposal"]
    require(c._planning_handoff_task is asyncio.current_task() and s.is_paused
            and s.stage == Stage.ANALYSIS and is_final_review(s) and not c._active_safety_sources()
            and not (s.stop_requested or s.safe_stop_requested or s.emergency_stop_requested)
            and review["verified"] is True and review["status"] == "returned" and session == review["session_id"]
            and finished(s, session) and not _guardian_resume_hold(c), "a verified final removal")
    total = planned_cycles(s)
    s.is_paused = False
    try:
        await after_transition(c, Stage.VISION, cycle_index=s.loop_count + 1, total_cycles=total)
    finally:
        s.is_paused = True
    saved, _ = await asyncio.to_thread(load, c, s.run_id)
    token = saved.run_metadata.pop(KEY)
    require(c._state is s and s == saved and token["stage"] == "analysis"
            and _graph(c, s, live=True) == token["graph"] and not _guardian_resume_hold(c)
            and not c._active_safety_sources(), "the same result-only handoff")
    path = run_directory(c._deps.run_root, s.run_id, exact_child=True) / "recovery/results.json"
    claim_recovery(path.parents[1], _claim(path, token["version"]).name, dict(_identity(s), stage=token["stage"]))
    s.run_metadata[KEY] = saved.run_metadata[KEY] = token
    await _perform(c, s, saved, token)


async def resume(c):
    """Claim exactly the saved cursor, then let the ordinary graph finish the final review."""
    from app.resume_routing import _guardian_resume_hold
    from app.saved_runs import ERRORS, no_active_work
    async with c._error_resume_lock:
        s, root = c._state, c._deps.run_root
        rid = s.run_id
        try:
            if rejection := await c._plc_service_start_rejection():
                return rejection
            saved, _ = await asyncio.to_thread(load, c, rid)
            token = saved.run_metadata[KEY]
            require(c._state is s and s == saved and s.is_paused and s.stage.value in STAGES
                    and no_active_work(c) and not _guardian_resume_hold(c)
                    and not c._is_planning_test_spec(s.current_experiment_spec) and is_final_review(s)
                    and token["stage"] == s.stage.value and _graph(c, s, live=True) == token["graph"],
                    "the unchanged paused result stage and approved program")
            run = run_directory(root, rid, exact_child=True)
            path = run / "recovery/results.json"
            claim_recovery(run, _claim(path, token["version"]).name, dict(_identity(s), stage=token["stage"]))
        except ERRORS as exc:
            return dict(ok=False, status="blocked", message=str(exc), run_id=rid)

        c._set_planning_handoff_task(asyncio.create_task(_perform(c, s, saved, token)))
        return dict(ok=True, status="postprocessing", run_id=rid)
