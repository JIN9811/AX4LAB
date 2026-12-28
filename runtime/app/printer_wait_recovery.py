"""Resume an already-started printer job, never submit a second print.

Checkpoints are explicit, local, integrity-checked operator recovery artifacts.
The one-cycle boundary belongs to this recovery request, not experiment defaults.
"""
from collections import deque
from copy import deepcopy
import hashlib
import json
import os
import stat
from pathlib import Path

from app.run_recovery import run_directory


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _park(specimen):
    result = specimen.get("print_result") or {}
    return (specimen.get("existing_specimen") is True and result.get("existing_specimen") is True
            and result.get("post_print_action") == "lower_bed" and result.get("published") is True
            and result.get("print_body_skipped") is True)


def validate_boundary(snapshot, planning, run_id):
    state = snapshot['state']
    if snapshot.get('is_running') or planning.get('is_planning_busy') or state['run_id'] != run_id:
        raise ValueError('Recovery requires the exact inactive run')
    if state['stage'] not in {'vision', 'specimen', 'error'}:
        raise ValueError('Not a printer completion boundary')
    if any(state.get(key) for key in ('stop_requested', 'safe_stop_requested', 'emergency_stop_requested')):
        raise ValueError('Safety recovery is required first')
    metadata = state.get('run_metadata') or {}
    if metadata.get('active_safety_sources'):
        raise ValueError('Active safety source')
    messages = planning.get('messages') or []
    specimen = metadata.get('specimen_result') or {}
    spec = state.get('current_experiment_spec') or {}
    last = messages[-1] if messages else {}
    message = last.get("content", "")
    park_error = (state["stage"] == "vision" and spec.get("existing_specimen") is True
                  and _park(specimen) and not metadata.get("mtc_execution")
                  and not metadata.get("vision_operator_intervention")
                  and message.endswith("ValueError: Empty-bed completion not verified on the assigned printer."))
    record = metadata.get("printer_wait_recovery") or {}
    observed = (state.get("is_paused") and state["stage"] == "specimen"
                and record.get("status") == "ready"
                and record.get("reason") in {"printer_observation_lost", "server_restart"}
                and record.get("run_id") == run_id and record.get("loop_id") == state.get("loop_count")
                and record.get("specimen_id") == spec.get("specimen_id")
                and record.get("device_assignment") == specimen.get("device_assignment")
                and record.get("task_id") == str(((specimen.get("print_result") or {}).get("post_publish_status") or {}).get("task_id")))
    if not observed and (last.get("ok") is not False or not (park_error or "printer completion wait timed out:" in message)):
        raise ValueError('Latest handoff did not fail at printer completion wait')
    if not spec.get('specimen_id') or specimen.get('specimen_id') != spec['specimen_id']:
        raise ValueError('Specimen identity mismatch')
    post = (specimen.get('print_result') or {}).get('post_publish_status') or {}
    if not post.get('task_id') or str(post.get('status')).lower() not in {'running', 'started', 'printing'}:
        raise ValueError('No bound started printer task')
    binding = specimen.get('device_assignment') or {}
    if (not binding.get('resource') or not binding.get('revision') or not binding.get('printer_profile_id')
            or binding.get('action', {}).get('run_id') != run_id or
                    binding.get('action', {}).get('specimen_id') != spec['specimen_id']):
        raise ValueError('Printer assignment mismatch')
    if specimen.get('printer_completion_verified'):
        raise ValueError('Printer completion already consumed')
    return state, specimen, str(post['task_id'])


def _transcript_folder(root, run_id, state, planning):
    run = run_directory(root, run_id)
    if not _park(state["run_metadata"]["specimen_result"]) and Path(planning["transcript_path"]).resolve().parent == run:
        return run
    session = planning["planning_session_id"]
    origin = (state["run_metadata"].get("experimental_setup_source") or {}).get("session_id")
    if not session or session != origin or planning["state"]["run_id"] != run_id:
        raise ValueError("Incorrect planning origin for this print")
    folder = run_directory(root, session, exact_child=True)
    if json.loads((folder / "experimental_setup.json").read_text())["session_id"] != session:
        raise ValueError("Setup belongs to a different planning session")
    return folder


def save_checkpoint(snapshot, planning, root, run_id, *, pause_before_equipment=False):
    state, specimen, task_id = validate_boundary(snapshot, planning, run_id)
    run = run_directory(root, run_id)
    transcript = Path(planning['transcript_path']).resolve()
    if transcript.parent != _transcript_folder(root, run_id, state, planning) or transcript.name != 'live_planning_transcript.jsonl':
        raise ValueError('Transcript must belong to this run')
    # Full durable agent output must agree with the live execution identity.
    result_path = run / f"runtime/loops/loop-{state['loop_count'] + 1:06d}/specimen_agent/attempt-000001/result.json"
    result = json.loads(result_path.read_text())['data']['specimen_result']
    if result.get('device_assignment') != specimen.get('device_assignment'):
        raise ValueError('Archived assignment differs')
    if result.get('specimen_id') != specimen['specimen_id'] or str(result['print_result']['post_publish_status'].get('task_id')) != task_id:
        raise ValueError('Archived printer execution differs')
    if _park(specimen):
        if not _park(result) or result.get("printer_completion_verified"):
            raise ValueError("Archived park differs")
        artifact = Path(result["sliced_path"]).resolve()
        start = result["print_result"]
        if (not artifact.name.endswith(".lower-bed.gcode.3mf")
                or artifact.name != start["post_publish_status"]["file_name"] + ".gcode.3mf"
                or digest(artifact) != start["upload"]["sha256"]
                or json.loads(transcript.read_text().splitlines()[-1]) != planning["messages"][-1]):
            raise ValueError("Changed park artifact or transcript")
    else:
        artifact = Path(result['slicer_result']['sliced_artifact_path']).resolve()
    folder = run / 'recovery'
    folder.mkdir(exist_ok=True, mode=0o700)
    path = folder / 'printer_wait.json'
    if path.exists():
        raise ValueError('Printer recovery checkpoint already exists; preserve it')
    payload = {'schema':'printer_wait_recovery.v1','run_id':run_id,'snapshot':snapshot,'planning':planning,
               'task_id':task_id,'result_path':str(result_path),'result_sha256':digest(result_path),
               'artifact_path':str(artifact),'artifact_sha256':digest(artifact),
               'transcript_path':str(transcript),'transcript_sha256':digest(transcript),
               'stop_after_this_cycle':bool((state.get('run_metadata', {}).get('printer_wait_recovery') or {}).get('stop_after_this_cycle'))}
    if pause_before_equipment:
        if not _park(specimen):
            raise ValueError("Expected an existing specimen")
        payload["pause_before_equipment"] = True
    encoded = json.dumps(payload, ensure_ascii=False)
    with path.open('x', encoding='utf-8') as stream:
        stream.write(json.dumps({'sha256':hashlib.sha256(encoded.encode()).hexdigest(),'payload_json':encoded}, ensure_ascii=False))
    path.chmod(0o600)
    return {'checkpoint':str(path),'run_id':run_id,'task_id':task_id,'sha256':digest(path)}


def _decode_envelope(raw):
    envelope = json.loads(raw)
    payload = envelope["payload_json"]
    if hashlib.sha256(payload.encode()).hexdigest() != envelope["sha256"]:
        raise ValueError("Printer checkpoint integrity mismatch")
    return json.loads(payload)


def recorded_wait(run, run_id):
    """Describe a saved printer wait without polling the printer or loading referenced artifacts."""
    unknown = {"status": "unverified", "current_outcome": "unknown"}
    folder = run / "recovery"
    path = folder / "printer_wait.json"
    # Polling a historical run must have bounded I/O even for a legacy full-state checkpoint.
    limit = 1024 * 1024
    try:
        if run.name != run_id or run.is_symlink() or not stat.S_ISDIR(folder.lstat().st_mode):
            return unknown
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            return unknown
    except FileNotFoundError:
        return {"status": "not_recorded", "current_outcome": "unknown"}
    except OSError:
        return unknown
    try:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            if not os.path.samestat(info, os.fstat(stream.fileno())):
                return unknown
            raw = stream.read(info.st_size + 1)
        if len(raw) != info.st_size:
            return unknown
        saved = _decode_envelope(raw)
        if saved["schema"] != "printer_wait_recovery.v1" or saved["run_id"] != run_id:
            return unknown
        state, specimen, task = validate_boundary(saved["snapshot"], saved["planning"], run_id)
        specimen_id = specimen["specimen_id"]
        if (saved["task_id"] != task or not isinstance(specimen_id, str)
                or len(task) > 256 or len(specimen_id) > 256):
            return unknown
        return {"status": "recorded_wait", "stage_at_save": state["stage"], "task_id": task,
                "specimen_id": specimen_id, "current_outcome": "unknown"}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, RecursionError):
        return unknown


def load_checkpoint(root, run_id):
    path = run_directory(root, run_id) / 'recovery/printer_wait.json'
    saved = _decode_envelope(path.read_text())
    validate_boundary(saved['snapshot'], saved['planning'], run_id)
    for name in ('result', 'artifact'):
        if digest(saved[f'{name}_path']) != saved[f'{name}_sha256']:
            raise ValueError(f'{name} changed since checkpoint')
    return saved


def restore_checkpoint(controller, run_id, *, empty_pan_confirmed=False):
    from orchestrator.state import OrchestratorState, Stage
    if controller.snapshot().get('is_running') or controller._planning_request_lock.locked() or controller._state.stage != Stage.IDLE:
        raise ValueError('Restore requires a fresh inactive server')
    if controller._active_safety_sources() or any(getattr(controller._state, key) for key in
            ('stop_requested','safe_stop_requested','emergency_stop_requested')):
        raise ValueError('Safety recovery required before restore')
    saved = load_checkpoint(controller._deps.run_root, run_id)
    transcript = Path(saved['transcript_path'])
    origin = _transcript_folder(controller._deps.run_root, run_id, saved['snapshot']['state'], saved['planning'])
    if transcript.resolve().parent != origin or digest(transcript) != saved['transcript_sha256']:
        raise ValueError('Transcript changed since checkpoint')
    restored = OrchestratorState.model_validate(saved['snapshot']['state'])
    # Preserve the full durable owner payload rather than a compact UI projection.
    result = json.loads(Path(saved['result_path']).read_text())['data']['specimen_result']
    restored.run_metadata['specimen_result'] = result
    restored.run_metadata['printer_wait_recovery'] = {'status':'ready','task_id':saved['task_id'],
        'run_id':run_id,'loop_id':restored.loop_count,'specimen_id':result['specimen_id'],
        'device_assignment':result.get('device_assignment'),
        'stop_after_this_cycle':saved.get('stop_after_this_cycle', False)}
    if _park(result):
        from app.workcell_review import scale_binding
        spec = restored.current_experiment_spec
        if (not spec.get("existing_specimen") or restored.run_metadata.get("mtc_execution")
                or restored.run_metadata.get("transfer_tare") or restored.run_metadata.get("vision_operator_intervention")):
            raise ValueError("Cannot restore a park after placement or transfer")
        prior, current = spec["cas_scale"], scale_binding(controller)
        if prior != current:
            if any(prior[k] != current[k] for k in ("profile_id", "revision")):
                raise ValueError("Scale or revision changed")
            if not empty_pan_confirmed:
                raise ValueError("Confirm empty CAS pan for the reconnected scale")
            restored.run_metadata["printer_wait_recovery"].update(
                previous_scale=prior, reconnected_scale=current, empty_pan_confirmed=True)
            spec["cas_scale"] = current
        if saved.get("pause_before_equipment") is True:
            restored.run_metadata["printer_wait_recovery"]["pause_before_equipment"] = True
            spec["equipment_agentic_confirm_execute"] = False
    restored.is_paused = True
    install_session(controller, restored, saved['planning'])
    return {'ok':True,'status':'restored_awaiting_resume','run_id':run_id,'task_id':saved['task_id'],'actuation_performed':False}


def install_session(controller, restored, planning):
    from logging_system.logger_factory import build_logger_bundle
    from orchestrator.experimental_setup import SetupStore
    from app.controller import PLANNING_TRANSCRIPT_MEMORY_LIMIT
    run_id = restored.run_id
    transcript = Path(planning['transcript_path'])
    session_id = planning['planning_session_id']
    setup_store = SetupStore(transcript.parent, session_id)
    messages = deque(maxlen=PLANNING_TRANSCRIPT_MEMORY_LIMIT)
    total = 0
    with transcript.open() as stream:
        for line in stream:
            if line.strip():
                messages.append(json.loads(line)); total += 1
    bundle = build_logger_bundle(run_id=run_id, run_root=controller._deps.run_root, logging_config=controller._deps.logging_config)
    controller._state = restored
    controller._logger_bundle = bundle
    controller._planning_session_id = session_id
    controller._canonical_planning_transcript_path = transcript
    controller._experimental_setup_store = setup_store
    controller._experimental_setup_session = session_id
    controller._planning_messages = list(messages)
    controller._planning_message_total = total
    controller._planning_bootstrapped = True


async def resume_printer_wait(controller):
    import asyncio
    from orchestrator.state import Stage
    async with controller._error_resume_lock:
        state = controller._state
        record = state.run_metadata.get('printer_wait_recovery') or {}
        if record.get('status') == 'running' and controller._planning_handoff_active():
            return {'ok':True,'status':'already_resuming'}
        if (record.get('status') != 'ready' or controller.snapshot().get('is_running')
                or controller._planning_request_lock.locked() or record.get('run_id') != state.run_id
                or record.get('loop_id') != state.loop_count or record.get('specimen_id') != state.current_experiment_spec.get('specimen_id')):
            return {'ok':False,'status':'blocked','message':'Printer recovery is not at the saved inactive boundary'}
        if controller._active_safety_sources() or any(getattr(state, key) for key in
                ('stop_requested','safe_stop_requested','emergency_stop_requested')):
            return {'ok':False,'status':'blocked','message':'Safety recovery required first'}
        rejection = await controller._plc_service_start_rejection()
        if rejection:
            return rejection
        specimen = state.run_metadata['specimen_result']
        spec = deepcopy(state.current_experiment_spec)
        binding = specimen.get('device_assignment')
        if not binding or binding != record.get('device_assignment'):
            return {'ok':False, 'status':'reconciliation_required', 'message':'Verify original printer assignment'}
        try:
            fresh = await controller._read_specimen_printer_completion_status()
        except (KeyError, ValueError, OSError):
            return {'ok':False, 'status':'reconciliation_required', 'message':'Original printer unavailable or changed'}
        if (controller._state is not state or state.run_metadata.get("printer_wait_recovery") is not record
                or record["status"] != "ready" or controller._active_safety_sources()
                or state.stop_requested or state.safe_stop_requested or state.emergency_stop_requested):
            return {"ok": False, "status": "blocked", "message": "Printer wait changed during observation"}
        if (fresh.get('selected_printer') or {}).get('profile_id') != binding['printer_profile_id']:
            return {'ok':False, 'status':'reconciliation_required', 'message':'Wrong printer'}
        classified = controller._classify_specimen_printer_completion_status(fresh, started_seen=True,
            expected_job_names=controller._expected_specimen_printer_job_names(spec, specimen))
        if (str(classified.get('task_id')) != record['task_id'] or classified.get('job_matches_current') is False
                or classified.get('status') not in {'running','complete'}):
            return {'ok':False,'status':'blocked','message':'Current printer job does not match saved execution','observed':classified}
        if _park(specimen) and not controller._existing_specimen_terminal(specimen, fresh):
            return {"ok": False, "status": "blocked", "message": "Original park completion not verified"}
        record['status'] = 'running'
        state.is_paused = False
        state.stage = Stage.SPECIMEN

        async def continue_existing_job():
            try:
                completion = await controller._await_specimen_printer_completion_before_vision(spec, specimen)
                from app.device_recovery import retire
                retire(controller)
                if not completion or completion.get('task_id') != record['task_id']:
                    raise ValueError('Printer completion identity is not verified')
                updated = controller._apply_printer_completion_wait_to_specimen(specimen, completion)
                state.run_metadata['specimen_result'] = updated
                for key in ('fabrication_report','specimen_fabricated'):
                    if isinstance(updated.get(key), dict):
                        state.run_metadata[key] = updated[key]
                state.run_metadata['specimen_fabrication_report'] = updated.get('fabrication_report', {})
                controller._write_planning_artifacts(spec, specimen_result=updated)
                next_stage = controller._planning_tail_start_stage() or Stage.COMPLETE
                await controller._record_planning_orchestrator_transition(from_stage=Stage.SPECIMEN,to_stage=next_stage,payload=updated)
                await controller._record_planning_orchestrator_followup(stage=Stage.SPECIMEN,trigger='post_stage',payload=updated,next_stage=next_stage)
                record['status'] = 'tail_running'
                if record.get("pause_before_equipment"):
                    if next_stage != Stage.VISION:
                        raise ValueError("Existing specimen must resume in Vision")
                    result = await controller._run_planning_loop_tail(spec, cycle_index=record["loop_id"]+1,
                        total_cycles=controller._planning_cycle_limit(spec), resume_stage=next_stage,
                        pause_before_equipment=True)
                    if result.get("decision") == "paused_before_equipment":
                        record.update(status="paused_before_equipment", result=result)
                        return result
                elif record.get('stop_after_this_cycle'):
                    result = await controller._run_planning_loop_tail(spec, cycle_index=record['loop_id']+1,
                        total_cycles=controller._planning_cycle_limit(spec), resume_stage=next_stage)
                else:
                    context = state.run_metadata.get('_planning_resume_context') or {}
                    result = await controller._run_planning_cycle_series(first_spec=spec,
                        design_constraints=context.get('design_constraints') or spec.get('constraints') or {},
                        start_cycle=record['loop_id']+1, resume_tail_stage=next_stage)
                # A successful function return with a Guardian safe-stop is not
                # a successfully completed experiment cycle.
                failed_owner = any(getattr(owner, 'success', None) is False and
                    getattr(owner, 'run_id', None) == state.run_id and
                    getattr(owner, 'loop_id', None) == record['loop_id']
                    for owner in getattr(state, 'agent_status', {}).values())
                finished = result.get('ok') and result.get('decision') in {'continue','stop','complete'} and not failed_owner
                record.update(status='cycle_finished' if finished else 'needs_attention', result=result)
                # This task never invokes the next Design/Specimen stage.
                if record.get('stop_after_this_cycle'):
                    state.is_paused = True
                await controller._emit_control_event('printer_recovery.cycle_boundary','Recovered cycle returned; next cycle not started',
                    {'run_id':state.run_id,'recovery':dict(record),'one_cycle_only':bool(record.get('stop_after_this_cycle'))})
                return result
            except Exception as exc:
                record.update(status='failed',error=f'{type(exc).__name__}: {exc}')
                state.is_paused = True
                await controller._append_planning_message({'role':'system','ok':False,'content':record['error']},
                    event_type='printer_recovery.failed',level='ERROR',message='Printer recovery stopped; no print resubmission')
                return {'ok':False,'message':record['error']}

        controller._set_planning_handoff_task(asyncio.create_task(continue_existing_job()))
        return {'ok':True,'status':'resuming_existing_printer_job','run_id':state.run_id,'task_id':record['task_id'],'one_cycle_only':bool(record.get('stop_after_this_cycle'))}


def _archived_park_attempt(run_root, binding):
    """Recover context for a human review only. A trace is not a device receipt."""
    import ast
    import re
    from datetime import datetime

    action = binding["action"]
    run_id = action["run_id"]
    log = run_directory(run_root, run_id, exact_child=True) / "structured.jsonl"
    if log.parent.is_symlink() or log.is_symlink() or not log.is_file():
        return None
    marker = "RuntimeError: printer.prepare failed: "
    attempt = None
    with log.open("rb") as stream:
        while raw := stream.readline(4 * 1024 * 1024):
            if not raw.endswith(b"\n") and len(raw) == 4 * 1024 * 1024:
                return None
            if marker.encode() not in raw:
                continue
            try:
                event = json.loads(raw)
                if event.get("run_id") != run_id or event.get("event_type") != "exception":
                    continue
                trace = event["payload"]["stack_trace"]
                for line in trace.splitlines():
                    if not line.startswith(marker):
                        continue
                    if len(line) > 256 * 1024:
                        return None
                    row = ast.literal_eval(line[len(marker):])
                    owner = row["device_assignment"]
                    if owner["action"] != action:
                        continue
                    if (any(str(owner[k]) != str(binding[k]) for k in ("station", "resource", "revision", "printer_profile_id"))
                            or row["run_id"] != run_id or row["specimen_id"] != action["specimen_id"]
                            or row["tool"] != "printer.prepare" or row["mode"] != "live" or row["ok"] is not False):
                        return None
                    result = row["print_result"]
                    start, upload = result["start"], result["upload"]
                    checks = result["artifact_integrity_validation"]
                    draft = row["project_file_draft"]["payload"]["print"]
                    name, seq = draft["subtask_name"], start["sequence_id"]
                    sha = checks["actual_sha256"]
                    published = datetime.fromisoformat(start["published_at"])
                    remote = result["remote_path"]
                    filename = name + ".gcode.3mf"
                    if upload.get("route") == "http_artifact":
                        # Parse the recorded export only. Never fetch or expose its bearer URL.
                        from urllib.parse import urlsplit
                        url = urlsplit(remote)
                        if (url.scheme not in ("http", "https") or not url.hostname or "@" in url.netloc
                                or url.query or url.fragment
                                or not re.fullmatch(r"/printer-artifacts/bambu/[0-9a-f]{32}/" + re.escape(filename), url.path)
                                or upload["filename"] != filename
                                or any(source["url"] != remote for source in (start, upload, draft))):
                            return None
                    elif remote != filename:
                        return None
                    if (result["existing_specimen"] is not True or result["print_body_skipped"] is not True
                            or result["post_print_action"] != "lower_bed" or result["published"] is not True
                            or result["status"] != "published_not_observed" or start["published"] is not True
                            or start["command"] != "project_file" or start["ok"] is not True
                            or not re.fullmatch(r"[0-9a-f]{32}\.lower-bed", name)
                            or result["post_publish_status"]["expected_subtask_name"] != name
                            or not re.fullmatch(r"[0-9]{1,20}", seq) or seq != draft["sequence_id"]
                            or upload["remote_path"] != remote
                            or checks["ok"] is not True or not re.fullmatch(r"[0-9a-f]{64}", sha)
                            or sha != upload["sha256"] or sha != checks["expected_sha256"] or published.tzinfo is None):
                        return None
                    previous = str(row["device_screen"]["job"].get("task_id") or "")
                    candidate = dict(sequence_id=seq, subtask_name=name, artifact_sha256=sha,
                                     published_at=published.isoformat(), previous_task_id=previous)
                    if attempt is not None and attempt != candidate:
                        return None
                    attempt = candidate
            except (AttributeError, KeyError, TypeError, ValueError, SyntaxError, RecursionError, OverflowError):
                return None
    return attempt


def _compare_park_attempt(manager, binding, attempt):
    """Advisory, live comparison only. Never turn a stale or matching report into a receipt."""
    from device_bridges.printer_fleet import dispatch
    from device_bridges.printer_fleet.monitoring import MqttMonitor

    try:
        scoped = dispatch.bound_manager(manager, binding)
        profile = scoped.fleet_selection()[0]
        if profile.station != binding["station"] or profile.profile_id != binding["printer_profile_id"]:
            raise ValueError("Wrong station")
    except (KeyError, ValueError, OSError):
        return {"comparison": "binding_changed"}
    try:
        status = scoped.prepare(dict(runtime_mode="live", health_only=True, status_only=True,
                                     skip_ftps_probe=True, force_mqtt_refresh=True))
    except (KeyError, ValueError, OSError, TimeoutError):
        return {"comparison": "unavailable"}
    snapshot = status.get("mqtt_snapshot") or {}
    if (not dispatch.fresh_state(status, profile) or snapshot.get("retained")
            or not status.get("observation_only") or not status.get("error_fields_observed")
            or not scoped._recent_observation(snapshot.get("received_at"), MqttMonitor.MAX_AGE)):
        return {"comparison": "not_fresh"}
    task = str(status.get("observed_job_id") or "").strip()
    state = str(status.get("observed_job_state") or "").upper()
    name = status.get("observed_job_file_name")
    queue = ((status.get("device_screen") or {}).get("motion") or {}).get("queue") or {}
    counts = [queue.get(k) for k in ("total", "number", "status")]
    queue_known = all(type(v) in (int, float) and 0 <= v < float("inf") for v in counts)
    cancelled = state in {"CANCELLED", "CANCELED", "ABORTED"}
    if not cancelled and state not in {"IDLE", "FINISH", "FINISHED"}:
        comparison = "not_terminal"
    elif not queue_known:
        comparison = "queue_unknown"
    elif any(counts):
        comparison = "queue_not_empty"
    elif task and task == attempt["previous_task_id"]:
        comparison = "previous_job"
    elif (task in ("", "0", attempt["sequence_id"])
          or not scoped._bambu_post_publish_expected_subtask_matches(attempt["subtask_name"], name)):
        comparison = "unrelated_job"
    elif cancelled:
        comparison = "matching_cancel"
    elif state not in {"FINISH", "FINISHED"}:
        comparison = "not_terminal"
    else:
        comparison = "matching_finish"
    return dict(comparison=comparison, observed_task_id=task, state=state,
                received_at=snapshot["received_at"], queue_total=queue.get("total"),
                queue_empty=not any(counts) if queue_known else None)


def _park_review(run_root, item, *, record=False):
    """An on-site report belongs to one attempt, never to the next job or to its release."""
    from datetime import datetime, timezone
    from app.run_recovery import claim_recovery

    binding, attempt = item["device_assignment"], item["park_attempt"]
    run = run_directory(run_root, binding["action"]["run_id"], exact_child=True)
    file = run / "recovery" / ("park-observation-" + attempt["subtask_name"] + ".json")
    review = {"needs": ["station_clearance"] if item.get("rejection") else ["attempt_terminal", "station_clearance"]}
    if file.parent.is_symlink() or file.is_symlink():
        raise ValueError("Invalid observation location")
    if record and not file.exists():
        live = item.get("observation") or {}
        if live.get("comparison") != "previous_job" or live.get("queue_empty") is not True:
            raise ValueError("Expected fresh previous-job telemetry and an empty queue")
        claim_recovery(run, file.name, dict(device_assignment=binding, park_attempt=attempt,
                       source="onsite_operator_report", motion_observed=False,
                       recorded_at=datetime.now(timezone.utc).isoformat(), at_recording=live))
    if file.is_file() and file.stat().st_size <= 16384:
        try:
            note = json.loads(file.read_bytes())
            live = note["at_recording"]
            if (note["device_assignment"] == binding and note["park_attempt"] == attempt
                    and note["source"] == "onsite_operator_report" and note["motion_observed"] is False
                    and live["comparison"] == "previous_job" and live["queue_empty"] is True
                    and live["observed_task_id"] == attempt["previous_task_id"]
                    and isinstance(note["recorded_at"], str)):
                review["operator_report"] = dict(motion_observed=False, recorded_at=note["recorded_at"],
                    at_recording=dict(comparison="previous_job", queue_empty=True))
        except (TypeError, ValueError, KeyError, RecursionError):
            pass
    return review


def inspect_printer_claims(memory_root, run_id, *, run_root=None, manager=None, reported_no_motion=None):
    """Read outstanding dispatches, including pre-receipt databases, without migration."""
    import sqlite3
    from contextlib import closing

    path = Path(memory_root) / "device_claims.sqlite3"
    if not path.is_file():
        return []
    claims = []
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "claims" not in tables:
            return []
        for row in db.execute("SELECT * FROM claims WHERE status NOT IN ('aborted', 'released')"):
            action = dict(zip(("run_id", "cycle", "specimen_id", "stage", "operation", "attempt"),
                              json.loads(row["action"]), strict=True), digest=row["digest"])
            if action["run_id"] != run_id or action["stage"] != "spc":
                continue
            assignment = dict(action=action, station=row["station"], resource=row["resource"],
                              printer_profile_id=row["profile_id"], revision=row["revision"])
            item = dict(device_assignment=assignment, task_id=row["task_id"] or None, status=row["status"])
            if "park_rejections" in tables:
                stored = db.execute("SELECT receipt FROM park_rejections WHERE action=?", (row["action"],)).fetchone()
                if stored:
                    item["rejection"] = json.loads(stored["receipt"])
            claims.append(item)
    if run_root is not None:
        for item in claims:
            if item["status"] == "reconciliation_required" and not item["task_id"]:
                context = _archived_park_attempt(run_root, item["device_assignment"])
                if context:
                    item["park_attempt"] = context
                    if manager is not None:
                        item["observation"] = _compare_park_attempt(manager, item["device_assignment"], context)
                    item["recovery_review"] = _park_review(run_root, item)
    if reported_no_motion is not None:
        matches = [i for i in claims if (i.get("park_attempt") or {}).get("subtask_name") == reported_no_motion]
        if len(matches) != 1 or manager is None:
            raise ValueError("Expected the unique original park request")
        item, = matches
        item["recovery_review"] = _park_review(run_root, item, record=True)
    return claims


def release_idle_park(memory_root, run_id, subtask, *, run_root, manager):
    """Retire an abandoned allocation only, without certifying the old motion."""
    from experiments.resource_claims import ClaimStore

    rows = inspect_printer_claims(memory_root, run_id, run_root=run_root)
    matches = [row for row in rows if not row.get("rejection")
               and (row.get("park_attempt") or {}).get("subtask_name") == subtask]
    if len(matches) != 1 or not subtask:
        raise ValueError("Expected one unresolved empty-bed request for this run")
    row, = matches
    binding, attempt = row["device_assignment"], row["park_attempt"]
    live = _compare_park_attempt(manager, binding, attempt)
    return ClaimStore(memory_root).release_idle_park(binding, attempt, live)


def _receipt_in_order(timestamp, event_time):
    """The receipt belongs to a specific dispatch, independent of recovery delay."""
    from datetime import datetime, timezone
    try:
        return (datetime.fromisoformat(event_time) <= datetime.fromisoformat(timestamp)
                <= datetime.now(timezone.utc))
    except (ValueError, TypeError, OverflowError):
        return False


def _review_park_rejection(record, kind, binding, proof):
    rejection = record.get("rejection")
    if (record.get("outcome") != "rejected_before_start" or record.get("task_id") is not None
            or record.get("revision") != binding["revision"]
            or not isinstance(rejection, dict) or rejection.get("error") != "2705004002"):
        raise ValueError("Expected an exact rejected park receipt, not a printer job")
    if not _receipt_in_order(record.get("timestamp"), rejection.get("received_at")):
        raise ValueError("Expected review recorded after the same rejection")
    if kind == "terminal":
        proof.update(outcome="rejected_before_start", rejection=rejection)
    elif (record.get("station_clear") is not True or type(record.get("pending_jobs")) is not int
          or record["pending_jobs"] != 0 or rejection != proof.get("rejection")):
        raise ValueError("Expected independent clearance of the same station and empty queue")


def reconcile_operator_receipts(memory_root, run_id, document, *, run_root=None, manager=None):
    """Reconcile a lost acknowledgement using two independent local operator records."""
    import getpass
    from experiments.resource_claims import ClaimStore
    binding = document["device_assignment"]
    action = binding["action"]
    if action["run_id"] != run_id:
        raise ValueError("Wrong run for recovery")
    live_park = document.get("outcome") == "observed_park_terminal"
    task_id = document["task_id"]
    if live_park:
        if manager is None or run_root is None or task_id is not None or not document.get("park_attempt"):
            raise ValueError("A live check of the original park is required")
        rows = inspect_printer_claims(memory_root, run_id, run_root=run_root)
        matches = [row for row in rows if not row.get("rejection")
                   and row.get("park_attempt") == document["park_attempt"]
                   and all(binding.get(k) == v for k, v in row["device_assignment"].items())]
        if len(matches) != 1:
            raise ValueError("No matching unresolved park")
        binding = matches[0]["device_assignment"]
        attempt = matches[0]["park_attempt"]
    elif run_root is not None and document.get("outcome") != "rejected_before_start":
        attempt = _archived_park_attempt(run_root, binding)
        if attempt:
            task_id = str(document.get("task_id") or "").strip()
            if not task_id or task_id in (attempt["previous_task_id"], attempt["sequence_id"]):
                raise ValueError("The original printer job is required, not a previous job or transmission number")
    proof = {"operator": getpass.getuser(), "reason": document["reason"], "resource": binding["resource"]}
    for kind in ("terminal", "clearance"):
        file = Path(document[kind + "_file"])
        if not file.is_file() or file.is_symlink() or file.stat().st_size > 1024 * 1024:
            raise ValueError("Expected a local receipt")
        raw = file.read_bytes()
        record = json.loads(raw)
        if document.get("outcome") == "rejected_before_start":
            _review_park_rejection(record, kind, binding, proof)
        if live_park:
            if (not _receipt_in_order(record.get("timestamp"), attempt.get("published_at"))
                    or record.get("outcome") != document["outcome"]
                    or record.get("revision") != binding["revision"] or record.get("park_attempt") != attempt):
                raise ValueError("Expected review recorded after the same park attempt")
            if kind == "clearance" and (record.get("station_clear") is not True
                    or type(record.get("pending_jobs")) is not int or record["pending_jobs"] != 0):
                raise ValueError("A separate station clearance is required")
        if (record.get("kind") != kind or record.get("action") != action
                or record.get("resource") != binding["resource"] or record.get("station") != binding["station"]
                or record.get("printer_profile_id") != binding["printer_profile_id"]
                or not record.get("timestamp") or record.get("verified") is not True
                or record["task_id"] != document["task_id"]):
            raise ValueError("Recovery receipt does not match the original dispatch")
        proof[kind + "_ref"] = hashlib.sha256(raw).hexdigest()
    if live_park:
        live = _compare_park_attempt(manager, binding, attempt)
        if live["comparison"] not in {"matching_finish", "matching_cancel"} or live.get("queue_empty") is not True:
            raise ValueError("No matching terminal park on the original printer")
        task_id = live["observed_task_id"]
        proof.update(outcome="observed_park_terminal", terminal_state=live["state"],
                     observed_at=live["received_at"], park_attempt=attempt)
    return ClaimStore(memory_root).recover(action, binding, dict(proof, terminal=True, cleared=True,
                                                               task_id=task_id))


if __name__ == '__main__':
    import argparse
    from urllib.request import urlopen
    from utils.launcher_settings import api_base_url
    parser = argparse.ArgumentParser()
    parser.add_argument('run_id')
    parser.add_argument('--url', default=api_base_url())
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--inspect-claims', action='store_true', help='Read outstanding assignments and recorded refusals.')
    mode.add_argument('--compare-park', action='store_true',
                      help='Read fresh telemetry for an archived park attempt. No recovery or dispatch.')
    parser.add_argument('--report-no-motion', metavar='SUBTASK',
                        help='With --compare-park, record an on-site observation only. No release or dispatch.')
    mode.add_argument('--release-idle-park', metavar='SUBTASK',
                      help='Release only an abandoned empty-bed allocation on an idle printer. Never replay it.')
    mode.add_argument('--reconcile-claim', type=Path, help='Local operator evidence JSON. Never starts a printer.')
    parser.add_argument("--pause-before-equipment", action="store_true",
                        help="Checkpoint an existing specimen for transfer and weighing only.")
    args = parser.parse_args()
    if args.report_no_motion is not None and not args.compare_park:
        parser.error('--report-no-motion requires --compare-park')
    if args.inspect_claims or args.compare_park or args.reconcile_claim or args.release_idle_park is not None:
        from utils.runtime_paths import current_paths
        paths = current_paths()
        document = json.loads(args.reconcile_claim.read_bytes()) if args.reconcile_claim else {}
        manager = None
        if args.compare_park or args.release_idle_park is not None or document.get("outcome") == "observed_park_terminal":
            from device_bridges.printer_fleet.bridge import PrinterDeviceBridgeManager
            from utils.config_loader import load_all_configs
            config = load_all_configs(paths.runtime_root / "configs", paths=paths)
            manager = PrinterDeviceBridgeManager.from_devices_config(
                config["devices"], repo_root=paths.repository_root, paths=paths)
        if args.release_idle_park is not None:
            print(json.dumps(release_idle_park(paths.memory_root, args.run_id, args.release_idle_park,
                                               run_root=paths.run_root, manager=manager)))
            raise SystemExit(0)
        if args.reconcile_claim:
            print(json.dumps(reconcile_operator_receipts(paths.memory_root, args.run_id, document,
                                                         run_root=paths.run_root, manager=manager)))
            raise SystemExit(0)
        print(json.dumps(inspect_printer_claims(paths.memory_root, args.run_id,
                                                run_root=paths.run_root, manager=manager,
                                                reported_no_motion=args.report_no_motion)))
        raise SystemExit(0)
    def get(path):
        with urlopen(args.url + path, timeout=20) as response:
            return json.load(response)
    snapshot, planning = get('/api/state'), get('/api/planning/session')
    current = get('/api/state')
    if current['state']['current_experiment_spec'] != snapshot['state']['current_experiment_spec'] or current['state']['run_id'] != args.run_id or current.get('is_running'):
        raise ValueError('Run moved while capturing checkpoint')
    print(json.dumps(save_checkpoint(snapshot, planning, Path('runs'), args.run_id, pause_before_equipment=args.pause_before_equipment)))
