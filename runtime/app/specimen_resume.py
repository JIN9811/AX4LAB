"""Retry only proven pre-device SPC failures through the normal planning loop.

A local tool ticket is retryable only with matching archived no-send and aborted
claim records. Every retry re-enters the normal SPC and printer admission path.
"""
import asyncio
from contextlib import closing
import sqlite3
from collections import Counter
from copy import deepcopy
import hashlib
import json

from app.run_recovery import run_directory
from orchestrator.state import Stage


PURE_TOOLS = frozenset({
    'geometry.generate_metamaterial_stl', 'geometry.check_mesh_quality',
    'geometry.check_manufacturability', 'artifact.create_specimen_handoff',
})


def current_failure(state):
    owner = state.agent_status.get('specimen_agent')
    return bool(state.stage == Stage.ERROR and owner and owner.success is False
                and owner.run_id == state.run_id and owner.loop_id == state.loop_count)


def _confirmed_no_send(controller, events):
    """Correlate nested tool results with the allocation journal, without changing either."""
    from agents.specimen.agent import SpecimenMakingAgent
    from experiments.resource_claims import ClaimStore, action_key

    state = controller._state
    spec = state.current_experiment_spec
    if not spec.get('printer_profile_id'):
        return False
    ticket = [(e['event'], e['payload']['tool'], e['payload'].get('data')) for e in events
              if e.get('event') in {'tool_started', 'tool_result', 'tool_failed'}
              and e.get('payload', {}).get('tool') not in PURE_TOOLS]
    if [(kind, name) for kind, name, _ in ticket] != [
            ('tool_started', 'experiment.evaluate'), ('tool_started', 'printer.prepare'),
            ('tool_result', 'printer.prepare'), ('tool_result', 'experiment.evaluate')]:
        return False
    response, evaluation = ticket[2][2], ticket[3][2]
    if (not isinstance(response, dict) or not isinstance(evaluation, dict)
            or evaluation.get('bridge_result') != response
            or evaluation.get('run_id') != state.run_id or evaluation.get('experiment_id') != state.experiment_id
            or evaluation.get('ok') is not False or evaluation.get('status') != 'blocked'
            or not evaluation.get('failure_code') or evaluation['failure_code'] != response.get('failure_code')
            or response.get('published') is not False or not response.get('dispatch_receipt')
            or not SpecimenMakingAgent._printer_not_dispatched(state, spec['specimen_id'], evaluation, response)):
        return False
    assignment = response['device_assignment']
    action = assignment['action']
    if (assignment.get('printer_profile_id') != spec['printer_profile_id']
            or action.get('operation') != 'print' or action.get('stage') != 'spc'
            or action.get('attempt') != 1 or not action.get('digest')):
        return False
    path = ClaimStore(controller._paths.memory_root).path
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True)) as db:
        row = db.execute("""SELECT digest,resource,station,profile_id,revision FROM claims
            WHERE action=? AND status='aborted' AND task_id=''""", (action_key(action),)).fetchone()
    return row == (action['digest'], assignment['resource'], assignment['station'],
                   assignment['printer_profile_id'], str(assignment['revision']))


def validate(controller):
    state = controller._state
    if (not current_failure(state) or controller.snapshot().get('is_running')
            or controller._planning_handoff_active() or controller._planning_request_lock.locked()):
        raise ValueError('SPC retry requires an inactive same-cycle failed owner')
    if controller._active_safety_sources() or any(getattr(state, key) for key in
            ('stop_requested', 'safe_stop_requested', 'emergency_stop_requested')):
        raise ValueError('Resolve safety controls before SPC retry')
    spec = state.current_experiment_spec
    context = state.run_metadata.get('_planning_resume_context') or {}
    cycle = state.loop_count + 1
    if not isinstance(context, dict) or not isinstance(context.get('current_spec'), dict):
        raise ValueError('Missing SPC continuation context')
    if (not spec.get('specimen_id') or context.get('cycle_index') != cycle
            or context.get('current_spec', {}).get('specimen_id') != spec['specimen_id']
            or int(context.get('total_cycles') or 0) < cycle):
        raise ValueError('SPC continuation context does not match the current specimen/cycle')
    loop = run_directory(controller._deps.run_root, state.run_id) / 'runtime/loops' / f'loop-{cycle:06d}'
    for name in ('vision_agent', 'manipulation_agent', 'equipment_agent', 'analysis_agent', 'knowledge_agent', 'bo_agent'):
        if list((loop / name).glob('attempt-*')):
            raise ValueError('Downstream execution exists; refusing to repeat fabrication')
    attempts = sorted((loop / 'specimen_agent').glob('attempt-*'))
    if not attempts:
        raise ValueError('No durable SPC attempt; cannot prove that printing was not started')
    sources = []
    for folder in attempts:
        manifest_path = folder / 'manifest.json'
        manifest = json.loads(manifest_path.read_text())
        if not isinstance(manifest, dict):
            raise ValueError('Invalid SPC manifest')
        if (manifest.get('run_id') != state.run_id or manifest.get('loop_index') != state.loop_count
                or manifest.get('specimen_id') != spec['specimen_id']
                or manifest.get('agent') != 'specimen_agent' or manifest.get('status') != 'failed'
                or manifest.get('archive_status') != 'complete' or manifest.get('pending_tools') != 0
                or not manifest.get('execution_id')):
            raise ValueError('SPC archive is incomplete, successful, or belongs to another execution')
        events_path = folder / 'events.jsonl'
        events = [json.loads(line) for line in events_path.read_text().splitlines() if line.strip()]
        if any(not isinstance(e, dict) or not isinstance(e.get('payload', {}), dict) for e in events):
            raise ValueError('Invalid SPC event archive')
        calls = [event.get('payload', {}).get('tool') for event in events if event.get('event') == 'tool_started']
        finished = [e.get('payload', {}).get('tool') for e in events if e.get('event') in {'tool_result','tool_failed'}]
        if (not calls or (any(tool not in PURE_TOOLS for tool in calls)
                          and (context['current_spec'] != spec or not _confirmed_no_send(controller, events)))
                or Counter(calls) != Counter(finished)
                or not events or events[-1].get('event') != 'agent_finished'
                or events[-1].get('payload', {}).get('status') != 'failed'):
            raise ValueError('SPC may have contacted a device; use job-bound recovery, never reprint blindly')
        result = json.loads((folder / 'result.json').read_text())
        if not isinstance(result, dict) or result.get('status') != 'failed':
            raise ValueError('SPC result is not a terminal failure')
        sources.append({'execution_id': manifest['execution_id'], 'manifest_path': str(manifest_path),
                        'events_sha256': hashlib.sha256(events_path.read_bytes()).hexdigest()})
    return {'run_id': state.run_id, 'loop_id': state.loop_count, 'cycle_index': cycle,
            'specimen_id': spec['specimen_id'], 'sources': sources}


async def resume(controller):
    async with controller._error_resume_lock:
        if controller._planning_handoff_active():
            return {'ok': True, 'status': 'already_resuming', 'run_id': controller._state.run_id}
        try:
            boundary = validate(controller)
        except (ValueError, OSError, KeyError, TypeError, AttributeError, sqlite3.Error) as exc:
            return {'ok': False, 'status': 'blocked', 'message': str(exc)}
        rejection = await controller._plc_service_start_rejection()
        if rejection:
            return rejection
        # Recheck after the awaited PLC query; it must not change the boundary.
        try:
            if validate(controller) != boundary:
                raise ValueError('SPC recovery boundary changed')
        except (ValueError, OSError, KeyError, TypeError, AttributeError, sqlite3.Error) as exc:
            return {'ok': False, 'status': 'blocked', 'message': str(exc)}
        state = controller._state
        spec = deepcopy(state.current_experiment_spec)
        context = deepcopy(state.run_metadata['_planning_resume_context'])
        record = {**boundary, 'status': 'running', 'scope': 'pre_device_retry'}
        state.run_metadata['specimen_retry'] = record
        state.is_paused = False
        state.retry_counters.pop('specimen', None)

        async def proceed():
            try:
                result = await controller._run_planning_specimen_stage(spec)
                if result.get('pending'):
                    record.update(status='waiting_for_input', result=result)
                    return result
                result = await controller._run_planning_cycle_series(first_spec=spec,
                    design_constraints=context.get('design_constraints') or {}, start_cycle=boundary['cycle_index'])
                record.update(status='finished' if result.get('ok') else 'needs_attention', result=result)
                return result
            except Exception as exc:
                record.update(status='needs_attention', error=f'{type(exc).__name__}: {exc}')
                state.stage, state.is_paused = Stage.ERROR, True
                await controller._emit_control_event('specimen_retry.failed',
                    'SPC retry failed; cycle and original evidence retained', dict(record), level='ERROR')
                return {'ok': False, 'message': str(exc)}

        controller._set_planning_handoff_task(asyncio.create_task(proceed()))
        await controller._emit_control_event('run_resume', 'Resuming unprinted specimen through the normal SPC path', dict(record))
        return {'ok': True, 'status': 'resuming', 'run_id': state.run_id,
                'resume_stage': 'specimen', 'cycle_index': boundary['cycle_index']}
