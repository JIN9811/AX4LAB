"""Separate one-use recoveries for no motion and a verified empty exterior return."""
import asyncio
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
import stat
import re

from agents.core.guardian.agent import GuardianAgent
from agents.manipulation import scene_attempt
from agents.manipulation.decision import _digest
from agents.vision import pickup
from app.printer_wait_recovery import _transcript_folder, digest
from app.planning_display import PlanningDisplay
from app.run_recovery import run_directory, claim_recovery
from orchestrator.state import OrchestratorState, Stage, Mode


def require(check):
    if not check:
        raise ValueError('No matching unconsumed observation review')


def idle(state):
    require(not any((state.safe_stop_requested, state.stop_requested, state.emergency_stop_requested)))


def staged_source(state):
    """Identify the failed pickup. Its historical VIS request cannot authorize a retry."""
    m = state.run_metadata
    review = state.current_experiment_spec.get('workcell_transfer_review') or {}
    scope = pickup._scope(state)
    result = m.get('manipulation_result') or {}
    record = m.get('mtc_execution') or {}
    signal = (result.get('observation') or {}).get('vision_signal') or {}
    require(state.stage == Stage.GUARDIAN and state.is_paused and not m.get('scene_retry')
            and 'vision_operator_intervention' not in m
            and scope and scope.get('existing_specimen') and review.get('pickup_sequence') == 'staged_before_start'
            and result.get('status') == record.get('status') == 'FAILED'
            and result.get('robot_run_id') and result['robot_run_id'] == record.get('robot_run_id')
            and result.get('research') == record.get('research') and result.get('mtc_task') == record.get('mtc_task')
            and signal.get('schema') == 'vision_signal.v1' and signal == m.get('vision_signal')
            and not {'placement_id', 'hands_clear', 'specimen_placed'}.intersection(signal)
            and pickup._bound_request(state, result, dict(scope, pickup_sequence=review['pickup_sequence'])))
    return signal


def prior_return(run, state, record, rows, attempt):
    """Link the previous consumed admission to the actual second receipt."""
    from agents.manipulation.startup_retry import _scope
    m = state.run_metadata
    previous = m['scene_retry']
    packet = json.loads((run/'recovery/scene_review.json').read_text())
    first = packet['document']['snapshot']['state']['run_metadata']['mtc_execution']
    claim = json.loads((run/'recovery/scene_review.claim').read_text())
    receipt = record['receipt']
    require(_digest(packet['document']) == packet['digest'] and packet['document']['schema']=='scene_review.v1'
            and previous['prior_execution']==first and previous['scope']==_scope(state)
            and previous['status']=='submitted' and previous['decision']=='pending_guardian_review'
            and claim['status']=='confirmed' and claim['operator_confirmed'] is True
            and all(v==previous[k] for k,v in claim.items() if k!='status')
            and first['status']=='FAILED' and first['receipt']['error'].endswith(': Planning scene request timed out')
            and receipt['retry_of']==previous['source']==first['robot_run_id']
            and receipt['retry_approval']==previous['approval']==m['vision_operator_intervention']['placement_id']
            and record['robot_run_id']!=receipt['retry_of'] and 'MTC transfer FAILED: Printer pickup unavailable:' in receipt['error']
            and first['research']==record['research'] and first['mtc_task']==record['mtc_task']
            and receipt['xml_sha256']==first['receipt']['xml_sha256']
            and len(rows)==4 and rows[0]['id']==rows[1]['id']==previous['step']
            and rows[2]['id']==previous['replacement_step']!=previous['step']
            and [r['status'] for r in rows[:2]]==['running','unknown']
            and all(r['operation']=='transfer' and r['resources']==previous['resources'] for r in rows)
            and attempt['session_id']==previous['retry_session']==previous['session']+'-'+previous['approval']
            and len(attempt['history'])==1 and attempt['history'][0]['session_id']==previous['session'])
    return first['receipt']['error']


def boundary(snapshot, planning, root, run_id, *, returned=False, observation=None):
    raw = snapshot['state']
    run = run_directory(root, run_id, exact_child=True)
    state = OrchestratorState.model_validate(raw)
    m = state.run_metadata
    spec = state.current_experiment_spec
    chained = returned and observation is None
    history = []
    if observation is not None and m.get("scene_retry"):
        from app import observation_history
        history = observation_history.verified(run, state)
        require(history and observation not in {h["observation_return_proof"] for h in history})
    if observation is not None:
        from agents.equipment.qm100t_cycle import planned_trial
        from orchestrator.cycle_progress import planned_cycles
        frozen = m['_planning_resume_context']
        trial = spec['qm100t_trial']
        require(returned and re.fullmatch('[0-9a-f]{64}',observation) and state.mode == Mode.LIVE
                and not m.get('active_safety_sources') and not m.get('specimen_pipeline')
                and not any(m.get(k) for k in ('utm_clear_execution','equipment_workflow_execution_id',
                                              'equipment_explicit_restart','compression_review'))
                and not m.get('orchestrator_pending_handoff')
                and planned_cycles(state) == frozen['total_cycles'] == state.loop_count+1
                and frozen['cycle_index'] == frozen['total_cycles'] and frozen['current_spec'] == spec
                and frozen['phase']=='tail' and frozen['kind']=='planning_cycle_series'
                and planned_trial(state,spec,trial)==trial and spec.get('existing_specimen') is True)
    require(state.run_id == run_id and state.stage == Stage.GUARDIAN and state.is_paused
            and snapshot['is_running'] is False and not snapshot['equipment_runtime']['execution']
            and not planning.get('is_planning_busy') and bool(m.get('scene_retry')) == bool(chained or history)
            and not m.get('equipment_result') and not m.get('transfer_mass')
            and not m.get('manipulation_startup_retry') and not m.get('approval_blocked_stage')
            and spec.get('equipment_agentic_confirm_execute') is (observation is not None))
    idle(state)
    park = m.get('printer_wait_recovery') or {}
    scope = pickup._scope(state)
    require(scope and scope.get('existing_specimen'))
    if observation is None or park:
        require(bool(park.get('pause_before_equipment')) == (observation is None)
                and park['status'] == 'needs_attention' and park['run_id'] == run_id
                and park['task_id'] == scope['print_job_id'] and park['loop_id'] == state.loop_count
                and park['device_assignment'] == m['specimen_result']['device_assignment'])
    if 'vision_operator_intervention' in m:
        require(pickup.placement_matches(state, m['vision_operator_intervention'], status='resolved'))
    else:
        staged_source(state)
    transcript = Path(planning['transcript_path']).resolve()
    require(transcript.name == 'live_planning_transcript.jsonl'
            and transcript.parent == _transcript_folder(root, run_id, raw, planning)
            and PlanningDisplay._compact_planning_message_for_display(json.loads(transcript.read_text().splitlines()[-1])) == planning['messages'][-1])
    record = m['mtc_execution']
    receipt = record['receipt']
    task = record['mtc_task']
    research = dict(run_id=run_id, experiment_id=state.experiment_id, specimen_id=scope['specimen_id'],
                    loop_id=f'loop-{state.loop_count}', print_job_id=scope['print_job_id'])
    robot = record['robot_run_id']
    require(record['runtime_mode'] == 'live' and record['confirm_live_execute'] is True and record['dry_run'] is False
            and task == spec['mtc_task'] and task['target'] == 'physical' and task['mode'] == 'planning'
            and record['research'] == research and receipt['research'] == dict(research, target='physical')
            and record['status'] == receipt['status'] == 'FAILED' and receipt['plan_only'] is False
            and robot == receipt['id'] == receipt['robot_run_id'] and len(robot) == 32
            and receipt['execution_target'] == 'physical'
            and all(task[k] == receipt[k] for k in ('task_id','revision','mode'))
            and not any(k in receipt for k in ('utm_placement','measurements','pickup_execution','empty_return_review'))
            and receipt['error'] == receipt['message'] and (returned or ('retry_of' not in receipt and receipt['error'].endswith(': Planning scene request timed out'))))
    if observation is not None:
        require(not any(k in receipt for k in ('attachment','measurement_error','platen_return_review')))
        if not history:
            require(not any(k in receipt for k in ('retry_of','retry_approval'))
                    and receipt.get('observation_return_proof',observation) == observation)
        else:
            require(receipt.get('observation_retry_proof', observation) == observation)
    index = 2 if chained else len(history)+1
    result_path = run / f'runtime/loops/loop-{state.loop_count+1:06d}/manipulation_agent/attempt-{index:06d}/result.json'
    archived = json.loads(result_path.read_text())
    result = archived['data']['manipulation']
    require(archived['status'] == 'failed' and result == m['manipulation_result']
            and not result['ok'] and result['failure_code'] == 'MTC_EXECUTION_INCOMPLETE'
            and all(result[k] == receipt[k] for k in ('robot_run_id','node_states','xml_sha256','status','error')))
    key = _digest([run_id, state.loop_count, scope['specimen_id'], task['task_id']])
    attempt = m['manipulation_skill_attempts'][key]
    rows = [x for line in (run/'workcell.jsonl').read_text().splitlines() if line.strip()
            and (x := json.loads(line))['operation'] in ('transfer','measure','remove')]
    errors = [receipt['error']]
    if history:
        earlier = attempt['history']
        require(len(earlier)==len(history) and len(rows)==2*(len(history)+1)
                and result['session_id'] == history[-1]['retry_session']
                and rows[-1]['id'] == history[-1]['replacement_step']
                and len({x['id'] for x in rows}) == len(history)+1
                and all(x['resources'] == history[0]['resources'] and x['operation']=='transfer' for x in rows))
        for i, (prev, past) in enumerate(zip(history, earlier, strict=True)):
            require(past['session_id']==prev['session'] and past['status']=='start_attempted'
                    and past['task_id']==task['task_id'] and past['run_id']==run_id and past['loop_id']==state.loop_count
                    and rows[2*i]['id']==rows[2*i+1]['id']==prev['step']
                    and rows[2*i]['status']=='running' and rows[2*i+1]['status']=='unknown'
                    and rows[2*i+2]['id']==prev['replacement_step'] and prev['resources']==rows[2*i]['resources'])
        rows=rows[-2:]
    if chained:
        errors.insert(0, prior_return(run,state,record,rows,attempt))
        rows = rows[2:]
    require(len(rows) == 2 and rows[0]['id'] == rows[1]['id'] and rows[0]['status'] == 'running'
            and rows[1]['operation'] == 'transfer' and rows[1]['status'] == 'unknown'
            and rows[1]['manifest'] == str(result_path.with_name('manifest.json').relative_to(run))
            and all(rows[1][k] == scope[k] for k in ('run_id','loop_id','specimen_id'))
            and attempt['status'] == 'start_attempted' and attempt['session_id'] == result['session_id']
            and (chained or history or not attempt.get('history')))
    wait = m['guardian_recovery_wait']
    pressure = GuardianAgent._resolve_graph_gate_pressure(state)
    require(wait['status'] == 'waiting' and wait['action'] == 'recover'
            and all(wait[k] == scope[k] for k in ('run_id','loop_id','specimen_id'))
            and pressure['active_gate_count'] == len(errors)+len(history) and pressure['active_incident_count'] == 0
            and pressure['active_gates'] == wait['graph_gate_pressure']['active_gates'])
    require([g["gate_id"] for g in pressure["active_gates"][:len(history)]] == [r["failed_gate_id"] for r in history])
    for active, error in zip(pressure['active_gates'][len(history):],errors,strict=True):
        gate = next((g for g in m['guardian_gates'] if g['gate_id']==active['gate_id']),None)
        verify_gate(gate,error)
    return state, rows[1]


def verify_gate(gate,error):
    require(gate and gate['stage'] == 'manipulation' and gate['phase'] == 'post' and gate['decision'] == 'block'
            and gate['reason_code'] == 'AGENT_RESULT_FAILED'
            and [(a['reason_code'],a.get('source_path')) for a in gate['alarms'] if a['severity'] != 'warning']
                == [('AGENT_RESULT_FAILED','payload'),('MTC_EXECUTION_INCOMPLETE','payload.manipulation')]
            and gate['alarms'][1]['message'] == error.strip())


def verify_evidence(state, gate, review):
    """Bind the exact error packet, including any supplementary owner observations."""
    from agents.core.orchestrator.error_recovery import evidence
    expected = evidence(state, gate)
    if 'device_owners' in review['evidence']:
        m = state.run_metadata
        owners = review['evidence']['device_owners']
        require(isinstance(owners, dict) and owners and all(isinstance(x, dict) for x in owners.values())
                and review == m.get('latest_error_review') and review in m.get('error_reviews', []))
        expected['device_owners'] = owners
    require(review['evidence'] == expected)


def observation_gate(state):
    m = state.run_metadata
    gates = m['guardian_recovery_wait']['graph_gate_pressure']['active_gates']
    previous = m.get('scene_retry') or {}
    earlier = [*previous.get('observation_history', []), previous] if previous.get('observation_return_proof') else []
    require(gates and [g['gate_id'] for g in gates[:-1]] == [r['failed_gate_id'] for r in earlier])
    return gates[-1]


def verify_proposal(state, review):
    m = state.run_metadata
    source = m['mtc_execution']['robot_run_id']
    active = observation_gate(state)
    gate, = [g for g in m['guardian_gates'] if g['gate_id'] == active['gate_id']]
    verify_evidence(state, gate, review)
    require(review['status']=='reviewed' and review['owner']=='orchestrator_agent'
            and review['action']=='reobserve' and review['tool']=='route_failure' and review['call_id']
            and review['capability']['source']==source
            and review['capability']['operation']=='reobserve' and review['capability']['owner']=='vision_agent')


def paths(run, planning):
    return [run/'workcell.jsonl',run/'guardian_events.jsonl',Path(planning['transcript_path'])]


def save(snapshot, planning, root, run_id, *, proof=None, review=None):
    observation = None if review is None else review['capability']['proof']
    returned = proof is not None or observation is not None
    state, _ = boundary(snapshot, planning, root, run_id, returned=returned, observation=observation)
    run = run_directory(root, run_id, exact_child=True)
    document = dict(snapshot=snapshot, planning=planning,
                    files=[digest(p) for p in paths(run,planning)], schema='scene_review.v1')
    if observation is not None:
        require(proof is None)
        verify_proposal(state, review)
        document.update(schema='return_review.v1', observation_return_proof=observation, review=review)
    elif returned:
        require(re.fullmatch('[0-9a-f]{64}',proof))
        document.update(schema='return_review.v1',empty_return_review=proof)
    from app.observation_history import stem
    name = stem(state.run_metadata['mtc_execution']['robot_run_id'], observation and state.run_metadata.get('scene_retry')) if returned else 'scene_review'
    claim_recovery(run,name+'.json',dict(document=document, digest=_digest(document)))
    return state.run_metadata['mtc_execution']['robot_run_id']


def load(root, run_id, *, returned=False):
    run = run_directory(root, run_id, exact_child=True)
    from app.observation_history import pending, stem
    path = pending(run/'recovery') if returned else run/'recovery'/'scene_review.json'
    require(path.resolve() == path and stat.S_IMODE(path.stat().st_mode) == 0o600
            and not path.with_suffix('.claim').exists())
    envelope = json.loads(path.read_text())
    data = envelope['document']
    require(data['schema']==('return_review.v1' if returned else 'scene_review.v1') and _digest(data) == envelope['digest'])
    plan = data['planning']
    observation = data.get('observation_return_proof')
    state,row = boundary(data['snapshot'],plan,root,run_id,returned=returned,observation=observation)
    if observation is not None:
        require(path.stem == stem(state.run_metadata['mtc_execution']['robot_run_id'],state.run_metadata.get('scene_retry')))
        verify_proposal(state,data['review'])
        require(observation == data['review']['capability']['proof'])
        row = dict(row, observation_return_proof=observation, review=data['review'])
    elif returned:
        require(re.fullmatch('[0-9a-f]{64}',data['empty_return_review']))
        row = dict(row,empty_return_review=data['empty_return_review'])
    require([digest(p) for p in paths(run,plan)] == data['files'])
    return state,row,plan


def inactive(c):
    idle(c._state)
    require(not c.snapshot()['is_running'] and not c._active_safety_sources()
            and not c._planning_handoff_active() and not c._planning_request_lock.locked()
            and not c._admitting_execution)


def restore(c, run_id, *, returned=False):
    """Load a held workflow. Neither start a graph nor consume an operator confirmation."""
    from app.printer_wait_recovery import install_session
    inactive(c)
    require(c._state.stage == Stage.IDLE)
    state,row,plan = load(c._deps.run_root,run_id,returned=returned)
    attach_review(state, row, returned=returned)
    install_session(c, state, plan)
    key = 'return_review_wait' if returned else 'scene_review_wait'
    return dict(ok=True, status='review_required', run_id=run_id, placement_id=state.run_metadata[key]['placement']['placement_id'],
                robot_run_id=state.run_metadata['mtc_execution']['robot_run_id'], actuation_performed=False)


def attach_review(state, row, *, returned):
    pending = pickup._placement_request(pickup._scope(state)).data['vision_operator_intervention']
    key = 'return_review_wait' if returned else 'scene_review_wait'
    state.run_metadata[key] = dict(placement=pending, step=row['id'])
    if row.get('review'):
        state.run_metadata[key]['review'] = deepcopy(row['review'])


def verify_receipt(record, result):
    """The bridge derives first_failure from console events, not a wire field."""
    from device_bridges.lerobot.saved_runs import first_failure
    prior = record['receipt']
    if 'first_failure' in prior:
        require(first_failure(result) == prior['first_failure'])
        if 'first_failure' in result:
            require(result['first_failure'] == prior['first_failure'])
    require(all(result.get(k) == v for k, v in prior.items()
                if k not in ('schema', 'ok', 'robot_run_id', 'first_failure')))


async def review_console(record, proof=None, *, observation=None):
    from device_bridges.lerobot.saved_runs import _request, _check_pickup_task, Binding
    ident = record['robot_run_id']
    status = await _request('GET','/status','physical')
    backend = status['backend']
    require(not status.get('active_run') and backend.get('ready') is True
            and backend.get('busy') is False and backend.get('connected') is True
            and backend.get('environment') == 'physical' and backend.get('mode') == 'planning'
            and not backend.get('attachment') and backend.get('recovery_required') is False
            and (backend.get('execution_recovery') or {}).get('state') == 'ready')
    await _check_pickup_task(Binding.model_validate(record['mtc_task']))
    result = await _request('GET','/runs/'+ident,'physical')
    latest = (await _request('GET','/runs','physical'))['runs']
    if observation is not None:
        from app.observation_history import proof_for
        require(proof is None and proof_for(result)==observation and
                backend['execution_recovery'].get('home_hold') is True)
    elif proof is None:
        require(result.get('scene_retry_eligible') is True)
    else:
        require(result.get('empty_return_review')==proof)
    require(latest and latest[0]['id'] == ident)
    verify_receipt(record, result)


async def retry(c, run_id, req, *, returned=False):
    """Request fresh Vision and MAN decisions with an operator-reviewed terminal receipt."""
    from app.resume_routing import execution_approval_hold
    from app.workcell_review import scale_binding
    from agents.manipulation.startup_retry import _scope
    state = c._state
    m = state.run_metadata
    key = 'return_review_wait' if returned else 'scene_review_wait'
    marker = m.get(key) or {}
    placement = marker.get('placement') or {}
    require(state.run_id == run_id and placement.get('placement_id') == req.placement_id
            and m['mtc_execution']['robot_run_id'] == req.robot_run_id
            and all(x is True for x in ((req.empty_return_confirmed if returned else req.no_motion), req.specimen_placed, req.empty_pan, req.clear_platen, req.hands_clear)))
    old, row, _ = load(c._deps.run_root,run_id,returned=returned)
    require(row['id'] == marker['step'])
    prior = old.run_metadata.get('vision_operator_intervention')
    source = None if prior else staged_source(old)
    def current():
        inactive(c)
        require(c._state is state and state.stage == Stage.GUARDIAN and state.is_paused
                and not execution_approval_hold(c)
                and (source is None or staged_source(state) == source)
                and state.current_experiment_spec == old.current_experiment_spec
                and state.experiment_id == old.experiment_id and state.loop_count == old.loop_count
                and m.get(key) is marker and m.get('scene_retry')==old.run_metadata.get('scene_retry')
                and pickup.placement_matches(state, placement, status='waiting_for_specimen')
                and all(m.get(k) == old.run_metadata.get(k) for k in (
                    'guardian_gates','guardian_recovery_wait','incident_records','runtime_approvals',
                    'printer_wait_recovery','specimen_result','mtc_execution','manipulation_result',
                    'vision_operator_intervention','manipulation_skill_attempts','equipment_result','runtime_graph')))
    current()
    observation = row.get('observation_return_proof')
    if observation:
        require(marker.get('review')==row['review'] and (not prior or req.placement_id != prior['placement_id']))
    renewed = None
    if observation:
        from app.workcell_review import renew_removal
        from device_bridges.lerobot import saved_runs
        task = old.current_experiment_spec['removal']
        identity = await saved_runs.removal_identity(task['revision'], task['task_id'])
        renewed = renew_removal(old, identity, confirmed=req.removal_confirmed)
        current()
    await review_console(m['mtc_execution'],row.get('empty_return_review'),observation=observation)
    fresh = await c._read_specimen_printer_completion_status()
    if rejection := await c._plc_service_start_rejection():
        return rejection
    current()
    require(c._existing_specimen_terminal(m['specimen_result'],fresh))
    scale = scale_binding(c)
    spec = state.current_experiment_spec
    require(all(scale[k] == spec['cas_scale'][k] for k in ('profile_id','revision')))
    review = dict(source=req.robot_run_id, approval=req.placement_id, step=row['id'], resources=row['resources'],
                  session=m['manipulation_result']['session_id'], operator_confirmed=True,
                  confirmed_at=datetime.now(timezone.utc).isoformat(), checks=req.model_dump(),
                  prior_tare=deepcopy(m['transfer_tare']),
                  prior_scale=spec['cas_scale'], scale=scale, status='confirmed')
    if prior:
        review['prior_placement'] = deepcopy(prior)
    else:
        review['prior_pickup'] = deepcopy(source)
    run = run_directory(c._deps.run_root, run_id, exact_child=True)
    load(c._deps.run_root,run_id,returned=returned)
    if observation:
        require(c._planning_cycle_limit(spec) == state.loop_count+1)
        if old.run_metadata.get('scene_retry'):
            from app.observation_history import verified
            history = verified(run, old)
            require(history and req.placement_id not in {h['approval'] for h in history})
            review['observation_history'] = history
        review.update(observation_return_proof=observation, failed_gate_id=row['review']['evidence']['gate_id'],
                      recovery_call_id=row['review']['call_id'])
    elif returned:
        require(req.placement_id!=m['scene_retry']['approval'])
        review.update(empty_return_review=row['empty_return_review'],prior_review=deepcopy(m['scene_retry']))
    from app.observation_history import stem
    name = stem(review['source'],review.get('observation_history')) if returned else 'scene_review'
    claim_recovery(run,name+'.claim',review)
    spec['cas_scale'] = scale
    if renewed is not None:
        spec['removal_review'] = renewed.current_experiment_spec['removal_review']
    review['scope'] = _scope(state)
    m['scene_retry'] = review
    m['vision_operator_intervention'] = dict(placement, status='resolved', specimen_placed=True, hands_clear=True,
                                            resolved_at=review['confirmed_at'])
    marker['status']='consumed'
    async def continuation():
        try:
            idle(state)
            require(c._state is state and not c._active_safety_sources())
            state.is_paused = False
            with scene_attempt.admitted(state, review):
                if observation:
                    frozen = m['_planning_resume_context']
                    result = await c._run_planning_cycle_series(first_spec=deepcopy(spec),
                        design_constraints=deepcopy(frozen['design_constraints']),
                        start_cycle=state.loop_count+1, resume_tail_stage=Stage.VISION)
                else:
                    result = await c._run_planning_loop_tail(deepcopy(spec),cycle_index=state.loop_count+1,
                        total_cycles=c._planning_cycle_limit(spec),resume_stage=Stage.VISION,pause_before_equipment=True)
            review['decision'] = result.get('decision')
            if result.get('decision') == 'paused_before_equipment':
                m['printer_wait_recovery']['status'] = 'paused_before_equipment'
        except Exception as exc:
            review['error'] = f'{type(exc).__name__}: {exc}'
        finally:
            if state is c._state:
                completed = (observation and state.stage == Stage.COMPLETE and review.get('status') == 'verified'
                             and not review.get('error') and not state.is_paused)
                if not completed:
                    state.is_paused = True
                if observation and m.get('printer_wait_recovery'):
                    m['printer_wait_recovery']['status'] = 'cycle_finished' if completed else 'needs_attention'
                await c._emit_control_event('scene_review.returned','Reviewed transfer continuation ended',
                    {'run_id':run_id, 'decision':review.get('decision'), 'error':review.get('error')})
    c._set_planning_handoff_task(asyncio.create_task(continuation()))
    return dict(ok=True,status='resuming',run_id=run_id,resume_stage='vision',pause_before_equipment=observation is None)
