"""Select scoped recovery; ordinary running loops are never relaunched."""
import importlib

from orchestrator.state import Stage


ROUTES = (
    ('bo_budget_retry', 'app.bo_budget_recovery', 'resume'),
    ('vision_ros_retry', 'app.vision_ros_recovery', 'resume'),
    ('guardian_review_retry', 'app.guardian_review_recovery', 'resume_review'),
    ('equipment_selection_resume', 'app.equipment_selection_checkpoint', 'resume_selection'),
    ('vision_review_retry', 'app.vision_review_recovery', 'resume_vision_review'),
    ('printer_wait_recovery', 'app.printer_wait_recovery', 'resume_printer_wait'),
)


def _guardian_resume_hold(controller):
    from agents.core.guardian.agent import GuardianAgent
    from policies.guardian_condition import condition_id, evaluated_at
    from orchestrator.approval_binding import fingerprint
    state = controller._state
    metadata = state.run_metadata
    if GuardianAgent._resolve_graph_gate_pressure(state)["status"] == "fail":
        return "An unresolved Guardian condition requires scoped correction."
    if metadata.get("approval_blocked_stage"):
        return "The execution stage still requires approval."
    for item in (metadata.get("runtime_approvals") or {}).values():
        if not isinstance(item, dict) or item.get("source") != "guardian_gate":
            continue
        gate = item.get("guardian_gate") or {}
        if (gate.get("run_id"), gate.get("loop_id"), gate.get("stage")) != (state.run_id, state.loop_count, state.stage.value):
            continue
        if item.get("status") != "approved":
            return "Guardian operator review remains open."
        loop = controller._new_execution_run_loop(interval_seconds=0, on_event=None)
        if item.get("binding") != loop.approval_binding(state.stage):
            return "Guardian approval inputs changed; review again."
        resolved = evaluated_at({"created_at": item.get("resolved_at")})
        candidates = (row for row in metadata.get("guardian_gates") or [] if isinstance(row, dict)
                      and condition_id(row) == item.get("condition_id") and evaluated_at(row))
        current = max(candidates, key=evaluated_at, default=None)
        if (not resolved or not current or evaluated_at(current) <= resolved
                or (current.get("audit_log") or {}).get("reviewed_route_digest") != fingerprint(item["binding"])
                or current.get("decision") != "allow" or current.get("ok_for_next_stage") is not True):
            return "A fresh passing Guardian policy evaluation is required."
    return ""


async def dispatch(controller):
    state = controller._state
    if controller._active_safety_sources() or any(getattr(state, key) for key in
            ('stop_requested', 'safe_stop_requested', 'emergency_stop_requested')):
        return {'ok': False, 'status': 'blocked', 'message': 'Use the existing safety recovery controls first.'}
    from app.equipment_entry_resume import matches, resume as resume_equipment_entry
    if matches(state):
        return await resume_equipment_entry(controller)
    task = getattr(controller, '_run_task', None)
    active = controller._planning_handoff_active() or (task is not None and not task.done())
    if active:
        if not state.is_paused:
            return {'ok': True, 'status': 'already_running', 'run_id': state.run_id}
        boundary = (state.run_id, state.experiment_id, state.loop_count)
        rejection = await controller._plc_service_start_rejection()
        if rejection:
            return rejection
        if (controller._state is not state or boundary != (state.run_id, state.experiment_id, state.loop_count)
                or controller._active_safety_sources()
                or any(getattr(state, key) for key in
                       ('stop_requested', 'safe_stop_requested', 'emergency_stop_requested'))):
            return {'ok': False, 'status': 'blocked', 'message': 'Resume boundary or safety state changed.'}
        task = getattr(controller, '_run_task', None)
        if not (controller._planning_handoff_active() or (task is not None and not task.done())):
            return {'ok': False, 'status': 'blocked', 'message': 'Paused execution ended while checking Resume.'}
        hold = _guardian_resume_hold(controller)
        if hold:
            return {"ok": False, "status": "blocked", "message": hold}
        state.is_paused = False
        await controller._emit_control_event('run_resume', 'Existing paused execution resumed; no stage redispatched',
                                             {'status': 'resumed', 'operator_action': True})
        return {'ok': True, 'status': 'resumed', 'run_id': state.run_id}
    metadata = state.run_metadata
    from app.equipment_entry_resume import stopped_matches, resume_stopped
    if stopped_matches(state):
        return await resume_stopped(controller)
    for key, module, function in ROUTES:
        record = metadata.get(key) or {}
        if not isinstance(record, dict):
            continue
        if record.get('run_id') != state.run_id:
            continue  # Old recovery markers are audit, not current routing authority.
        if record.get('experiment_id') and record['experiment_id'] != state.experiment_id:
            continue
        if key in {'vision_ros_retry', 'vision_review_retry'} and record.get('status') == 'cycle_finished':
            if record.get('loop_id') == state.loop_count - 1 and state.stage == Stage.DESIGN:
                from app.vision_ros_recovery import resume_completed_cycle
                return await resume_completed_cycle(controller, recovery_key=key)
        loop = record.get('cycle') if key == 'guardian_review_retry' else record.get('loop_id')
        if loop != state.loop_count or record.get('status') not in {'ready', 'running'}:
            continue
        if record.get('specimen_id') and record['specimen_id'] != state.current_experiment_spec.get('specimen_id'):
            continue
        return await getattr(importlib.import_module(module), function)(controller)
    from app.specimen_resume import current_failure, resume
    if current_failure(state):
        return await resume(controller)
    from app.design_publication import CURSOR, resume_publication
    if CURSOR in metadata and state.stage in {Stage.DESIGN, Stage.SPECIMEN}:
        return await resume_publication(controller)
    if state.stage == Stage.ERROR:
        return None  # Existing proven Equipment terminal-review recovery remains authoritative.
    return {'ok': False, 'status': 'blocked', 'run_id': state.run_id,
            'message': 'No active paused execution or matching recovery checkpoint; no device action was started.'}
