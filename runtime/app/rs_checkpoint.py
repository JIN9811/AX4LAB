"""Paused, pre-printer MAN recovery. A saved design is evidence, never a service permit."""
import asyncio
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3

from app import saved_runs, workcell_review as wc
from app.printer_wait_recovery import digest
from app.run_recovery import claim_recovery, run_directory
from experiments.resource_claims import ClaimStore
from orchestrator.approval_binding import fingerprint, graph_config_digest
from orchestrator.runtime_payload import compact_runtime_payload
from orchestrator.state import Mode, OrchestratorState, Stage

KIND = "rs_preparation"
MARKER = "rs_preparation_restore"
require = saved_runs.require


def _undispatched(run, memory):
    path = ClaimStore(memory).path
    require(path.is_file() and not path.is_symlink())
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        tables = {t for t, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        require({"claims", "cell_owners"} <= tables)
        for table, field in (("claims","action"), ("cell_owners","owner"), ("cell_steps","owner")):
            if table in tables:
                # Older journals also contain opaque keys. Never ignore an ambiguous key for this run.
                query = (f"SELECT 1 FROM {table} WHERE CASE WHEN json_valid({field}) "
                         f"THEN json_extract({field},'$[0]')=? ELSE instr({field},?) > 0 END")
                require(not db.execute(query, (run.name, run.name)).fetchone())
        if "cell_run_ends" in tables:
            require(not db.execute("SELECT 1 FROM cell_run_ends WHERE run_id=?", (run.name,)).fetchone())
    loops = run / "runtime/loops"
    require(not loops.is_symlink() and all(i.name == "loop-000001" for i in loops.iterdir() if i.is_dir()))
    require(all(i.name in {"design_agent", "orchestrator_agent"}
                for i in (loops / "loop-000001").iterdir() if i.is_dir()))


def _evidence(state, session, root, memory):
    rid, m, spec = state.run_id, state.run_metadata, state.current_experiment_spec
    run = run_directory(root, rid, exact_child=True)
    b, step, prep = m["orchestrator_planning_boundary"], m["workcell"], m[KIND]
    require(state.mode == Mode.LIVE and state.stage == Stage.SPECIMEN and state.loop_count == 0
            and not (state.stop_requested or state.safe_stop_requested or state.emergency_stop_requested)
            and not any(m.get(k) for k in ("specimen_result", "_planning_resume_context", "specimen_pipeline",
                        "active_safety_sources", "mtc_execution", "approval_blocked_stage", "pending_design_publication"))
            and m["planning_cycle_contract"]["total_cycles"] == 1 and spec["existing_specimen"] is True
            and b["constraints"]["existing_specimen"] is True and b["design_started"] is True
            and b["status"] == "consumed" and b["workcell_review_required"] is True
            and b["experiment_id"] == state.experiment_id and b["key"] == f"{rid}:planning-design:{b['task_id']}"
            and prep["phase"] == "blocked" and prep["run_id"] == rid and prep["task"] == spec["mtc_task"])
    _undispatched(run, memory)
    info = saved_runs.progress(run)
    require(info and info["phase"] == "transition" and info["stage"] == "specimen"
            and info["operation"] == "design" and info["status"] == "completed"
            and info["step_id"] == step["id"] and info["specimen_id"] == spec["specimen_id"]
            and step["graph_hash"] == m["runtime_graph"]["graph_hash"])
    log = run / "workcell.jsonl"
    rows = [json.loads(row) for row in log.read_bytes().splitlines() if row.strip()]
    require(rows[-1] == step and all(row["operation"] == "design" for row in rows))
    sid = session["planning_session_id"]
    folder = run_directory(root, sid, exact_child=True)
    transcript = folder / "live_planning_transcript.jsonl"
    require(sid == m["experimental_setup_source"]["session_id"] and Path(session["transcript_path"]) == transcript)
    specimen = run_directory(run / "planning", spec["specimen_id"], exact_child=True)
    archived = specimen / "experiment_spec.json"
    manifest = run / step["manifest"]
    files = [log, run / "runtime/live-progress.json", archived, manifest, transcript, folder / "experimental_setup.json"]
    require(all(f.is_file() and f.resolve() == f for f in files)
            and manifest.is_relative_to(run / "runtime/loops") and archived.is_relative_to(run))
    record = json.loads(manifest.read_bytes())
    require(record["run_id"] == rid and record["execution_id"] == step["execution_id"]
            and record["experiment_id"] == state.experiment_id and record["loop_index"] == state.loop_count
            and record["agent"] == "design_agent" and record["status"] == "completed" and not record["pending_tools"])
    original = json.loads(archived.read_bytes())
    require(original == spec or compact_runtime_payload(original) == spec)
    if "geometry_receipt" in original:
        stl = specimen / "specimen.stl"
        require(not stl.is_symlink() and digest(stl) == original["geometry_receipt"]["artifacts"]["stl"]["sha256"])
    return run, original, [digest(f) for f in files]


def save(state, planning, root, memory):
    """Accept an inactive controller snapshot, including older unpaused MAN failures."""
    state = OrchestratorState.model_validate(state).model_copy(deep=True)
    require(not planning["is_running"] and not planning["is_planning_busy"]
            and planning["state"]["run_id"] == state.run_id and planning["state"]["stage"] == state.stage.value)
    session = {k: planning[k] for k in ("planning_session_id", "transcript_path")}
    run, spec, hashes = _evidence(state, session, root, memory)
    path = run / "recovery"
    require(not path.is_symlink() and (not path.exists() or not any(path.iterdir())))
    messages = [json.loads(row) for row in Path(session["transcript_path"]).read_bytes().splitlines() if row.strip()]
    require(len(messages) >= 2)
    design, failure = messages[-2:]
    summary = design["experiment_spec"]
    require(design["role"] == "design_ai" and design["ok"] and summary["specimen_id"] == spec["specimen_id"]
            and all(spec[k] == v for k,v in summary.items())
            and failure["role"] == "manipulation_ai" and failure["ok"] is False)
    reviews = list(state.run_metadata.get("runtime_approvals", {}).values())
    require(all(r["stage"] == "design" and r["status"] == "approved" for r in reviews))
    graph = reviews[0]["binding"]["graph_digest"] if reviews else None
    for key in ("runtime_approvals","vision_cycle_preparation","vision_cycle_ros_reload","manipulation_decision_cache"):
        state.run_metadata.pop(key, None)
    state.current_experiment_spec = {}
    state.is_paused = True
    claim_recovery(run, KIND + ".json", dict(state=state.model_dump(mode="json"), session=session,
                                             graph=graph, hashes=hashes))


def record_rejection(owner, state, entry):
    """Bind only this MAN error to the immutable checkpoint. Never bless the whole transcript."""
    stored = owner._planning_messages[-1] if owner._planning_messages else {}
    if (entry.get("role") != "manipulation_ai" or entry.get("ok") is not False
            or not all(stored.get(k) == v for k, v in entry.items())):
        return
    run = run_directory(owner._deps.run_root, state.run_id, exact_child=True)
    version = state.run_metadata[MARKER]
    data = (json.dumps(stored, ensure_ascii=False, default=str) + "\n").encode()
    # The GUI can retain a message in memory after a disk write error.
    # Never issue a receipt for a line that did not reach this transcript.
    with owner._planning_transcript_path().open("rb") as stream:
        if stream.seek(0, 2) < len(data):
            return
        stream.seek(-len(data), 2)
        if stream.read() != data:
            return
    claim_recovery(run, f"{KIND}-{stored['transcript_index']}.retry",
                   dict(version=version, sha256=hashlib.sha256(data).hexdigest()))


def _check_transcript(path, doc, actual):
    """Verify the original byte prefix, followed only by individually recorded MAN rejections."""
    expected = doc["hashes"][4]
    receipts = set(path.parent.glob(KIND + "-*.retry"))
    if not receipts:
        require(actual == expected)
        return
    version = digest(path)
    prefix, full = hashlib.sha256(), hashlib.sha256()
    index = 0
    with Path(doc["session"]["transcript_path"]).open("rb") as stream:
        for line in stream:
            full.update(line)
            if prefix.hexdigest() != expected:
                prefix.update(line)
            else:
                receipt = path.parent / f"{KIND}-{index}.retry"
                require(receipt in receipts and not receipt.is_symlink() and receipt.is_file())
                require(json.loads(receipt.read_bytes()) == dict(
                    version=version, sha256=hashlib.sha256(line).hexdigest()))
                message = json.loads(line)
                require(isinstance(message, dict) and message.get("role") == "manipulation_ai"
                        and message.get("ok") is False and message.get("transcript_index") == index)
                receipts.remove(receipt)
            if line.strip():
                index += 1
    require(not receipts and prefix.hexdigest() == expected and full.hexdigest() == actual)


def load(c, path):
    doc = json.loads(path.read_bytes())
    state = OrchestratorState.model_validate(doc["state"])
    require(state.is_paused and state.run_id == path.parent.parent.name
            and saved_runs.selection(c._deps.run_root, state.run_id) == path)
    graph = c._active_graph_config()
    require(graph and graph.id == state.run_metadata["runtime_graph"]["graph_id"]
            and (not doc["graph"] or graph_config_digest(graph) == doc["graph"]))
    run = path.parent.parent
    archive = run_directory(run / "planning", state.run_metadata["workcell"]["specimen_id"], exact_child=True)
    source = archive / "experiment_spec.json"
    require(source.resolve() == source and digest(source) == doc["hashes"][2])
    state.current_experiment_spec = json.loads(source.read_bytes())
    _, spec, hashes = _evidence(state, doc["session"], c._deps.run_root, c._deps.agent_context.paths.memory_root)
    require(hashes[:4] == doc["hashes"][:4] and hashes[5:] == doc["hashes"][5:])
    _check_transcript(path, doc, hashes[4])
    for key in ("removal_review", "workcell_transfer_review", "equipment_agentic_confirm_execute"):
        spec.pop(key, None)
    spec["qm100t_trial"].pop("confirmed", None)
    state.current_experiment_spec = spec
    state.run_metadata[MARKER] = digest(path)
    return state, doc["session"]


async def review(owner, command):
    """Use fresh workcell facts. No dispatch or automatic Resume during review."""
    from app import main, rs_startup
    from agents.equipment.qm100t_cycle import planned_trial
    from experiments import removal
    from device_bridges.printer_fleet.dispatch import manual_clearance
    state = owner._state
    b = state.run_metadata["orchestrator_planning_boundary"]
    if (getattr(owner, "_run_workcell", None) or (None,))[0] == b["key"]:
        require(command is None)
        wc.run_inputs(owner)
        return dict(status="ready", run_id=state.run_id)
    require(saved_runs.idle(owner))
    path = saved_runs.selection(owner._deps.run_root, state.run_id)
    saved, plan = await asyncio.to_thread(load, owner, path)
    require(owner._state is state and saved_runs.idle(owner) and saved == state
            and plan["planning_session_id"] == owner._planning_session_id)
    spec = saved.current_experiment_spec
    route, trial = spec["fabrication_route"], spec["qm100t_trial"]
    service = main.app.state.experiment_devices
    snap = service.snapshot()
    devices = wc.selection(owner._paths.memory_root)
    require(devices == spec["experiment_devices"] and snap["roles"]["robot"]["policy_matches"]
            and wc.requirements(owner) == (True, True)
            and wc.planning_printer.defaults(owner, b["constraints"])["printer_selection"] == spec["printer_selection"])
    view = dict(devices=devices, issues=[])
    await wc._inspect(owner, view, service, snap, True, True)
    wc._existing_pickup(wc.existing_printer_target(owner), view)
    scale = view.get("cas_scale") or {}
    require(saved_runs.idle(owner) and owner._state is state and saved == state and not view["issues"]
            and snap["revision"] == service.snapshot()["revision"] and view["routes"] == [route]
            and view["task"] == spec["mtc_task"] and view["removal"] == spec["removal"]
            and trial["flow_digest"] == view["flow_digest"] and trial["profile_id"] == devices["utm"]
            and all(scale[k] == spec["cas_scale"][k] for k in ("profile_id","revision")))
    wc.planning_trial.match(b["constraints"].get(wc.planning_trial.KEY) or {}, trial["parameters"])
    wc.planning_printer.match(b["constraints"].get(wc.planning_printer.KEY) or {}, view["routes"])
    schedule = wc.schedule(view, 1, 1, True)
    inputs = dict(experiment_devices=devices, size=spec["specimen_size_mm"], existing_specimen=True,
                  pickup_sequence=view["pickup_sequence"], mtc_task=view["task"], cas_scale=scale,
                  device_revision=snap["revision"], schedule=schedule,
                  qm100t_trial={k:v for k,v in trial.items() if k != "test_no"})
    if view.get("removal_identity"):
        inputs["removal_identity"] = view["removal_identity"]
    revision = fingerprint([state.run_metadata[MARKER], inputs, view.get("preparation_required")])
    if command is None:
        return dict(status="review_required", run_id=state.run_id, revision=revision,
                    devices=devices, size=inputs["size"], schedule=schedule, parameters=trial["parameters"],
                    issues=[], scale_reconnected=scale["session_id"] != spec["cas_scale"]["session_id"],
                    preparation_required=view.get("preparation_required", False))
    require(command.revision == revision and command.confirmed and command.transfer_fit_confirmed
            and command.empty_pan_confirmed and command.removal_confirmed
            and (not view.get("preparation_required") or command.prepare_rs))
    manager = main._printer_bridge_manager()
    profile = manager.config.profiles.get(route["printer"])
    require(profile and profile.verified and not manual_clearance(manager.for_profile(profile)))
    inputs["qm100t_trial"]["confirmed"] = True
    approved = planned_trial(saved, spec, inputs["qm100t_trial"])
    require(approved == dict(trial, confirmed=True))
    spec.update(cas_scale=scale, qm100t_trial=approved, equipment_agentic_confirm_execute=True,
                workcell_transfer_review=dict(run_id=state.run_id, specimen_id=spec["specimen_id"],
                    task=view["task"], size=inputs["size"], pickup_sequence=view["pickup_sequence"]))
    removal.issue(saved, spec["removal"])
    state.current_experiment_spec = spec
    owner._run_workcell = (b["key"], inputs)
    owner._rs_service_review = (b, fingerprint(inputs)) if command.prepare_rs else None
    rs_startup.hold_preparation(owner, b, spec, b["constraints"], state.run_metadata["planning_cycle_contract"]["total_cycles"])
    return dict(status="ready")


def claim(owner, state):
    """Consume the pre-printer cursor once, after MAN succeeds and before handoff."""
    version = state.run_metadata.get(MARKER)
    run = run_directory(owner._deps.run_root, state.run_id, exact_child=True)
    path = saved_runs.selection(owner._deps.run_root, state.run_id)
    require(path.stem == KIND and version == digest(path))
    _undispatched(run, owner._deps.agent_context.paths.memory_root)
    info = saved_runs.progress(run)
    require(info and info["step_id"] == state.run_metadata["workcell"]["id"]
            and info["status"] == "completed" and info["stage"] == "specimen"
            and info["operation"] == "design" and info["phase"] == "transition")
    source = run_directory(run / "planning", state.current_experiment_spec["specimen_id"], exact_child=True)
    require(digest(source / "experiment_spec.json") == json.loads(path.read_bytes())["hashes"][2])
    claim_recovery(run, KIND + ".claim", {"version":version})
