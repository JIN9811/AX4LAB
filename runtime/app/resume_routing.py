"""Select scoped recovery; ordinary running loops are never relaunched."""
import importlib

from orchestrator.state import Mode, Stage


ROUTES = (
    ('bo_budget_retry', 'app.bo_budget_recovery', 'resume'),
    ('vision_ros_retry', 'app.vision_ros_recovery', 'resume'),
    ('guardian_review_retry', 'app.guardian_review_recovery', 'resume_review'),
    ('equipment_selection_resume', 'app.equipment_selection_checkpoint', 'resume_selection'),
    ('vision_review_retry', 'app.vision_review_recovery', 'resume_vision_review'),
    ('printer_wait_recovery', 'app.printer_wait_recovery', 'resume_printer_wait'),
)


def execution_approval_hold(controller, *, stage=None):
    """Shared admission check for ordinary, scoped and emergency recovery."""
    from policies.guardian_condition import guardian_review_hold
    state = controller._state
    metadata = state.run_metadata
    if metadata.get("approval_blocked_stage"):
        return "The execution stage still requires approval."
    for review in (metadata.get("runtime_approvals") or {}).values():
        if not isinstance(review, dict) or review.get("source") != "module_gate":
            continue
        binding = review.get("binding") or {}
        if (binding.get("run_id", state.run_id) == state.run_id
                and binding.get("loop", state.loop_count) == state.loop_count
                and review.get("status") != "approved"):
            return "The execution stage still requires approval."

    def current_binding(owner):
        return controller._new_execution_run_loop(interval_seconds=0, on_event=None).approval_binding(owner)

    item = guardian_review_hold(state, current_binding, stage=stage)
    if item:
        if item.get("status") != "approved":
            return "Guardian operator review remains open."
        return "A fresh passing Guardian policy evaluation for the current route and inputs is required."
    return ""


def _guardian_resume_hold(controller):
    from agents.core.guardian.agent import GuardianAgent
    if GuardianAgent._resolve_graph_gate_pressure(controller._state)["status"] == "fail":
        return "An unresolved Guardian condition requires scoped correction."
    return execution_approval_hold(controller)


async def dispatch(controller):
    state = controller._state
    if controller._active_safety_sources() or any(getattr(state, key) for key in
            ('stop_requested', 'safe_stop_requested', 'emergency_stop_requested')):
        return {'ok': False, 'status': 'blocked', 'message': 'Use the existing safety recovery controls first.'}
    placement = state.run_metadata.get("vision_operator_intervention") or {}
    if (state.stage == Stage.VISION and placement.get("checkpoint") == "existing_specimen"
            and placement.get("status") == "waiting_for_specimen"):
        return {"ok": False, "status": "blocked",
                "message": "Vision 화면에서 시편 배치 완료와 작업 영역에서 손을 뺀 것을 확인해 주세요."}
    hold = execution_approval_hold(controller)
    if hold:
        return {"ok": False, "status": "blocked", "message": hold}
    from app.equipment_entry_resume import matches, resume as resume_equipment_entry
    if matches(state):
        return await resume_equipment_entry(controller)
    task = getattr(controller, '_run_task', None)
    active = controller._planning_handoff_active() or (task is not None and not task.done())
    waiting = getattr(controller, "_pending_rs_fabrication", None)
    if (state.stage == Stage.SPECIMEN and waiting
            and state.run_metadata.get("orchestrator_planning_boundary") is waiting.boundary):
        if active:
            return {"ok": True, "status": "already_running", "run_id": state.run_id}
        from app.rs_startup import resume
        return await resume(controller)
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
        from app.rs_startup import resume_services
        def same_pause():
            return (controller._state is state and state.is_paused
                    and boundary == (state.run_id, state.experiment_id, state.loop_count)
                    and (controller._planning_handoff_active() or (task is not None and not task.done())))
        try:
            await resume_services(controller, current=same_pause)
        except (RuntimeError, ValueError, OSError) as exc:
            return dict(ok=False, status="blocked", message=str(exc))
        if not same_pause() or _guardian_resume_hold(controller):
            return dict(ok=False, status="blocked", message="Paused execution changed during Resume.")
        state.is_paused = False
        await controller._emit_control_event('run_resume', 'Existing paused execution resumed; no stage redispatched',
                                             {'status': 'resumed', 'operator_action': True})
        return {'ok': True, 'status': 'resumed', 'run_id': state.run_id}
    metadata = state.run_metadata
    if "result_continuation" in metadata:
        from app.result_continuation import resume
        return await resume(controller)
    if state.stage == Stage.BO and metadata.get("qm_knowledge"):
        from app.qm_bo import resume
        return await resume(controller)
    if state.stage == Stage.KNOWLEDGE and metadata.get("qm_analysis"):
        from app.qm_knowledge import resume
        return await resume(controller)
    if state.stage == Stage.ANALYSIS and metadata.get("qm_disposal"):
        from app.qm_analysis import resume
        return await resume(controller)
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
    if metadata.get("specimen_pipeline"):
        if state.mode == Mode.TEST and metadata["specimen_pipeline"].get("virtual"):
            from app.virtual_checkpoint import resume
            return await resume(controller, _guardian_resume_hold)
        from app.specimen_pipeline import resume_queue
        return await resume_queue(controller, _guardian_resume_hold)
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
