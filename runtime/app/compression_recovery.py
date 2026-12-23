"""Resume only a held QM stage after a verified late terminal transfer review."""
import asyncio
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
import stat

from agents.core.guardian.agent import GuardianAgent
from agents.equipment.qm100t_cycle import check_flow, flow_digest, planned_trial, trial_values
from agents.manipulation.decision import _digest
from agents.manipulation.saved_task import placement_context
from agents.manipulation.terminal_receipt import matches
from app.printer_wait_recovery import _transcript_folder, digest, install_session, load_checkpoint
from app.run_recovery import claim_recovery, run_directory
from app.scene_recovery import idle, inactive, paths, verify_gate
from experiments import transfer_mass
from experiments.workcell import Workcell, _identity
from orchestrator.state import Stage, Mode, OrchestratorState
from policies.guardian_gate import guardian_gate


def require(ok, message):
    if not ok:
        raise ValueError('Compression review: ' + message)


def results(run, index):
    folder = run / f'runtime/loops/loop-{index+1:06d}'
    return [folder / f'{agent}_agent/attempt-{n:06d}/result.json'
            for agent, n in [('manipulation', i) for i in range(1,5)] + [('vision',5)]]


def read(path):
    return json.loads(path.read_text())


def transfer_history(run, state, memory, archives):
    m = state.run_metadata
    info = m['terminal_review']
    second = m['scene_retry']
    first = second['prior_review']
    final = m['mtc_execution']['receipt']
    owner, identity = _identity(state)
    chain = [first, second, info]
    old = [first['prior_execution'], second['prior_execution'], info['prior']]
    ids = [item['step'] for item in chain] + [info['replacement_step']]
    sessions = [item['session'] for item in chain] + [info['session']]
    with Workcell(memory).transaction() as db:
        held = sorted(r[0] for r in db.execute('SELECT resource FROM cell_owners WHERE owner=?',(owner,)))
        steps = list(map(tuple,db.execute('SELECT id,session,status,operation FROM cell_steps WHERE owner=? AND ended IS NOT NULL ORDER BY rowid',(owner,))))
        require(held == info['resources'] and held and steps == list(zip(ids,sessions,
                ['superseded']*3+['completed'],['transfer']*4))
                and db.execute('SELECT COUNT(*) FROM cell_steps WHERE owner=?',(owner,)).fetchone()[0]==4,
                'workcell owner or step history changed')
    rows = [r for line in (run/'workcell.jsonl').read_text().splitlines()
            if (r:=json.loads(line))['operation'] in ('transfer','measure','remove')]
    require([r['id'] for r in rows]==[key for key in ids for _ in range(2)]
            and [r['status'] for r in rows]==['running','unknown']*3+['running','completed']
            and all(r['operation']=='transfer' and r['resources']==held
                    and all(r[k]==v for k,v in identity.items()) for r in rows), 'workcell log mismatch')
    folder = run/'recovery'
    blocked = [g for g in m['guardian_gates'] if g['stage']=='manipulation' and g['phase']=='post' and g['decision']=='block']
    require(len(blocked)==3 and len({x['gate_id'] for x in blocked})==3,'unexpected holds')
    for i, name in enumerate(('scene_review','return_review','terminal_review')):
        envelope = read(folder/(name+'.json'))
        doc = envelope['body' if i==2 else 'document']
        claim = read(folder/(name+'.claim'))
        before = doc['snapshot']['state']
        metadata = before['run_metadata']
        failed = archives[i]['data']['manipulation']
        gate = blocked[i]
        receipt = old[i]['receipt']
        spec = before['current_experiment_spec']
        require(doc['schema']==name+'.v1' and _digest(doc)==envelope['digest']
                and before['run_id']==state.run_id and before['experiment_id']==state.experiment_id
                and before['loop_count']==state.loop_count and old[i]==metadata['mtc_execution']
                and dict(spec,cas_scale=state.current_experiment_spec['cas_scale'])==state.current_experiment_spec
                and gate in metadata['guardian_gates'] and gate['run_id']==state.run_id
                and gate['experiment_id']==state.experiment_id and gate['loop_id']==state.loop_count
                and gate['audit_log']['agent_attempt']['task_id']==final['task_id']
                and gate['audit_log']['agent_attempt']['specimen_id']==identity['specimen_id']
                and archives[i]['status']=='failed' and failed==metadata['manipulation_result']
                and failed['failure_code']=='MTC_EXECUTION_INCOMPLETE' and failed['ok'] is False
                and failed['robot_run_id']==old[i]['robot_run_id']==receipt['id']
                and failed['session_id']==sessions[i] and old[i]['mtc_task']==state.current_experiment_spec['mtc_task']
                and old[i]['research']==m['mtc_execution']['research'] and chain[i]['resources']==held,
                'inconsistent '+name)
        verify_gate(gate,receipt['error'])
        if i<2:
            review = chain[i]
            following = old[1]['receipt'] if i==0 else final
            require(claim['status']=='confirmed' and claim['operator_confirmed'] is True
                    and all(review[k]==v for k,v in claim.items() if k!='status')
                    and claim['checks']['no_motion' if i==0 else 'empty_return_confirmed'] is True
                    and all(claim['checks'][k] is True for k in ('empty_pan','clear_platen','hands_clear','specimen_placed'))
                    and review['replacement_step']==ids[i+1] and review['retry_session']==sessions[i+1]
                    and old[i]['status']==receipt['status']=='FAILED'
                    and receipt['xml_sha256']==final['xml_sha256']
                    and receipt['id']==following['retry_of']==review['source']
                    and following['retry_approval']==review['approval']==claim['checks']['placement_id']
                    and (receipt['error'].endswith('Planning scene request timed out') if i==0 else
                         doc['empty_return_review']==claim['empty_return_review'] and bool(doc['empty_return_review'])),
                    'unverified recovery '+name)
        else:
            require(claim==dict(robot_run_id=final['id'],session=info['session'],step=info['step'])
                    and doc['final']==info['receipt']==final and info['prior_result']==failed
                    and doc['mass']==info['mass']==m['transfer_mass'] and matches(receipt,final),
                    'terminal receipt mismatch')
    return blocked


def verify(snapshot, plan, root, memory, rid):
    run = run_directory(root,rid,exact_child=True)
    state = OrchestratorState.model_validate(deepcopy(snapshot['state']))
    idle(state)
    m = state.run_metadata
    spec = state.current_experiment_spec
    trial = spec['qm100t_trial']
    require(not (run/'recovery/compression.claim').exists() and state.run_id==rid
            and state.is_paused and state.stage==Stage.EQUIPMENT and state.mode==Mode.LIVE
            and not snapshot['is_running'] and not snapshot['equipment_runtime']['execution']
            and not plan.get('is_planning_busy') and not m.get('active_safety_sources')
            and not any(m.get(k) for k in ('equipment_result','approval_blocked_stage','equipment_explicit_restart',
                                          'utm_clear_execution','compression_review','equipment_workflow_execution_id'))
            and m['printer_wait_recovery']['pause_before_equipment'] is True
            and m['printer_wait_recovery']['status']=='paused_before_equipment'
            and spec['equipment_agentic_confirm_execute'] is False,'not the unconsumed held equipment stage')
    transcript = Path(plan['transcript_path']).resolve()
    require(transcript.name=='live_planning_transcript.jsonl'
            and transcript.parent==_transcript_folder(root,rid,snapshot['state'],plan),'transcript mismatch')
    original = load_checkpoint(root,rid)['snapshot']['state']
    old = original['current_experiment_spec']
    require(old['equipment_agentic_confirm_execute'] is True
            and old['cas_scale']['profile_id']==spec['cas_scale']['profile_id']
            and dict(old,cas_scale=spec['cas_scale'],equipment_agentic_confirm_execute=False)==spec
            and original['experiment_id']==state.experiment_id and original['loop_count']==state.loop_count
            and planned_trial(state,spec,trial)==trial,'trial differs from original reviewed plan')
    files = results(run,state.loop_count)
    archives = [read(f) for f in files]
    blocked = transfer_history(run,state,memory,archives)
    mass = transfer_mass.require(state,memory)
    info = m['terminal_review']
    session = info['session']
    action = m['manipulation_result']
    vision = m['utm_verifications']['verification_1']
    artifact = vision['artifact']
    image = Path(artifact['path']).resolve()
    observation = archives[-1]['data']
    reported = archives[-2]['data']['manipulation']
    review = observation['manipulation_result_decision']
    require(info['status']=='checked' and info['decision']=='paused_before_equipment'
            and placement_context(state,session) and action['handoff_status']=='ready_for_equipment'
            and action['completion_status']=='verified_complete' and action['rollout_stop']['ok'] is True
            and action['rollout_stop']['session_id']==session and action['rollout_stop']['status']=='STOPPED'
            and reported['terminal_reconciliation'] is True and reported['tool']=='lerobot.manipulation.status'
            and all(reported[k]==action[k] for k in ('session_id','robot_run_id','status','ok','utm_placement','mtc_task'))
            and archives[-2]['data']['requested_next_stage']=='vision'
            and observation['requested_next_stage']=='equipment' and review['status']=='accepted'
            and review['run_id']==rid and review['loop_id']==state.loop_count and review['scope_valid'] is True
            and vision['evidence']==observation['observation']['vision_manipulation_completion']
            and vision['evidence']['rollout_stopped'] is True and vision['evidence']['session_id']==session
            and not vision['evidence'].get('blocking_reason') and not vision['evidence'].get('virtualized')
            and vision['confirmed'] is True and vision['status']=='confirmed'
            and artifact==observation['utm_completion_artifact_update'] and artifact['session_id']==session
            and artifact['run_id']==rid and artifact['specimen_id']==spec['specimen_id']
            and artifact['loop_id']==state.loop_count and artifact['detected'] is True
            and artifact['observation_id']==observation['observation']['observation_id']
            and not observation['observation']['anomaly'] and image.is_relative_to(run/'vision') and image.is_file(),
            'no accepted post-placement evidence')
    pressure = GuardianAgent._resolve_graph_gate_pressure(state)
    failures = [g['gate_id'] for g in blocked]
    wait = m['guardian_recovery_wait']
    require(pressure['active_gate_count']==3 and not pressure['active_incident_count']
            and [g['gate_id'] for g in pressure['active_gates']]==failures
            and wait['status']=='waiting' and wait['action']=='recover' and wait['run_id']==rid
            and wait['graph_gate_pressure']['active_gates']==pressure['active_gates'],'unrelated guardian condition')
    passed = [m['guardian_gates'][-3],m['guardian_gates'][-1]]
    rechecks = []
    for gate,archive,stage in zip(passed,archives[-2:],('manipulation','vision'),strict=True):
        require(archive['status']=='completed' and gate['stage']==stage and gate['phase']=='post'
                and gate['audit_log']['agent_attempt']['specimen_id']==spec['specimen_id']
                and gate['run_id']==rid and gate['experiment_id']==state.experiment_id
                and gate['loop_id']==state.loop_count and gate['created_at']>blocked[-1]['created_at']
                and gate['decision'] in ('allow','allow_with_warning') and gate['ok_for_next_stage'] is True,
                'missing successful '+stage+' gate')
        new = guardian_gate(state=state,stage=stage,phase='post',agent=gate['agent'],payload=archive['data'])
        require(new['decision'] in ('allow','allow_with_warning') and new['ok_for_next_stage'] is True,
                'Guardian blocked '+stage+' review')
        rechecks.append(new)
    require(passed[0]['audit_log']['agent_attempt']['work_id']==blocked[-1]['audit_log']['agent_attempt']['work_id']
            and passed[1]['audit_log']['agent_attempt']['task_id']=='utm_placement','unrelated terminal review')
    files.extend([*paths(run,plan),image,run/'recovery/printer_wait.json'])
    for name in ('scene_review','return_review','terminal_review'):
        files.extend(run/'recovery'/(name+ext) for ext in ('.json','.claim'))
    return state,dict(failures=failures,terminal=passed[0]['gate_id'],vision=passed[1]['gate_id'],
                      robot_run_id=action['robot_run_id'],mass=mass['sha256'],trial=deepcopy(trial),
                      files=[digest(f) for f in files],rechecks=rechecks)


def resolve(state, proof):
    """Keep the original decisions and alarms. Retire only the three linked failed transfers."""
    m = state.run_metadata
    evidence = {k:v for k,v in proof.items() if k!='rechecks'}
    resolution = dict(resolved_by=proof['vision'],resolved_at=proof['rechecks'][-1]['created_at'],
                      resolution='reviewed_terminal_transfer_and_placement',resolution_evidence=evidence)
    for gate in m['guardian_gates']:
        if gate['gate_id'] not in proof['failures']:
            continue
        gate['audit_log'].update(lifecycle='resolved',**resolution)
        for row in [*gate.get('incident_records',[]),*m['incident_records']]:
            if row.get('incident_id')==gate['gate_id'] and row.get('stage')=='manipulation':
                row.update(status='resolved',**resolution)
    pressure = GuardianAgent._resolve_graph_gate_pressure(state)
    require(pressure['status']!='fail' and not pressure['active_gate_count']
            and not pressure['active_incident_count'],'guardian pressure remains')
    m['guardian_recovery_wait'].update(status='resolved',**resolution)
    m['compression_review']=dict(status='held',proof=proof,pressure=pressure)


def save(snapshot, plan, root, memory, rid):
    state,proof = verify(snapshot,plan,root,memory,rid)
    shadow = state.model_copy(deep=True)
    resolve(shadow,proof)
    doc = dict(schema='compression.v1',snapshot=snapshot,plan=plan,files=proof['files'])
    claim_recovery(run_directory(root,rid,exact_child=True),'compression.json',
                   dict(body=doc,digest=_digest(doc)))
    return proof['trial']


def load(root, memory, rid):
    path = run_directory(root,rid,exact_child=True)/'recovery/compression.json'
    require(path.resolve()==path and stat.S_IMODE(path.stat().st_mode)==0o600,'private checkpoint required')
    envelope = read(path)
    doc = envelope['body']
    require(doc['schema']=='compression.v1' and envelope['digest']==_digest(doc),'checkpoint changed')
    state,proof = verify(doc['snapshot'],doc['plan'],root,memory,rid)
    require(proof['files']==doc['files'],'evidence changed')
    return state,doc['plan'],proof


async def robot_idle(record):
    from device_bridges.lerobot import saved_runs as bridge
    req = {k:record[k] for k in ('mtc_task','research','robot_run_id')}
    latest = (await bridge._request('GET','/runs','physical'))['runs']
    require(latest and latest[0]['id']==req['robot_run_id'] and latest[0]['status']=='SUCCEEDED'
            and await bridge._call('status',req)==record['receipt'],'terminal robot receipt changed')
    health = await bridge._request('GET','/status','physical')
    b = health['backend']
    require(not health.get('active_run') and b['ready'] is True and b['busy'] is False
            and b['connected'] is True and b['recovery_required'] is False and not b.get('attachment')
            and b['environment']=='physical' and b['mode']=='planning','robot not idle')


async def restore(c,rid):
    inactive(c)
    require(c._state.stage==Stage.IDLE,'restore on an idle service only')
    state,plan,proof = load(c._deps.run_root,c._deps.agent_context.paths.memory_root,rid)
    await robot_idle(state.run_metadata['mtc_execution'])
    inactive(c)
    require(c._state.stage==Stage.IDLE,'service changed during restore')
    # Preview the decision on a copy. Persist resolution only with the operator's claim.
    shadow = state.model_copy(deep=True)
    resolve(shadow,proof)
    install_session(c,state,plan)
    trial = proof['trial']
    return dict(ok=True,run_id=rid,status='held',actuation_performed=False,
                reviewed_gates=proof['failures'],trial=trial,values=trial_values(trial['parameters'],trial['test_no']),
                guardian_preview=shadow.run_metadata['compression_review']['pressure']['status'])


def check_approval(req,proof):
    trial = proof['trial']
    require(req.robot_run_id==proof['robot_run_id'] and req.test_no==trial['test_no']
            and req.flow_digest==trial['flow_digest'] and req.profile_id==trial['profile_id']
            and req.parameters.model_dump()==trial['parameters']
            and all(value is True for value in (req.specimen_centered,req.workcell_clear,req.protections_ready,
                                                 req.operator_present,req.confirm_compression_only)),
            'operator and exact trial confirmation required')


async def start(c,rid,req,flow_reader):
    from app.resume_routing import execution_approval_hold, _guardian_resume_hold
    inactive(c)
    state = c._state
    root = c._deps.run_root
    memory = c._deps.agent_context.paths.memory_root
    require(state.run_id==rid and state.is_paused and state.stage==Stage.EQUIPMENT
            and not execution_approval_hold(c),'stage unavailable')
    saved,_,proof = load(root,memory,rid)
    check_approval(req,proof)
    require(state==saved,'changed since checkpoint')
    await robot_idle(saved.run_metadata['mtc_execution'])
    if rejection:=await c._plc_service_start_rejection():
        return rejection
    flow = flow_reader(req.profile_id,requested_run_id=rid)
    check_flow(flow['flow'])
    require(flow['workspace_settings']['execution_mode']=='skill_flow'
            and flow['readiness']['ready'] is True and not flow['execution']
            and flow_digest(flow['flow'])==req.flow_digest,'flow changed or already started')
    inactive(c)
    require(c._state is state and state==saved and not execution_approval_hold(c),'held state changed')
    resolve(saved,proof)
    review = saved.run_metadata['compression_review']
    approval = dict(run_id=rid,confirmed_at=datetime.now(timezone.utc).isoformat(),operator=req.model_dump(),
                    proof=proof,pressure=review['pressure'])
    run = run_directory(root,rid,exact_child=True)
    claim_recovery(run,'compression.claim',approval)
    state.run_metadata = saved.run_metadata
    review = state.run_metadata['compression_review']
    review.update(status='claimed',operator=approval['operator'],confirmed_at=approval['confirmed_at'])

    async def continuation():
        try:
            idle(state)
            require(c._state is state and state.is_paused and state.stage==Stage.EQUIPMENT
                    and not c._active_safety_sources() and not _guardian_resume_hold(c)
                    and state.current_experiment_spec==saved.current_experiment_spec,'guardian or safety hold')
            spec = deepcopy(state.current_experiment_spec)
            check_approval(req,review['proof'])
            require(spec['qm100t_trial']==proof['trial'] and not c._is_planning_test_spec(spec),'trial changed')
            spec['equipment_agentic_confirm_execute']=True
            review['status']='submitted'
            state.is_paused=False
            outcome = await c._run_planning_loop_tail(spec,cycle_index=state.loop_count+1,
                    total_cycles=c._planning_cycle_limit(spec),resume_stage=Stage.EQUIPMENT,
                    pause_after_equipment=True)
            review['decision']=outcome.get('decision')
        except Exception as exc:
            review['error']=f'{type(exc).__name__}: {exc}'
        finally:
            if c._state is state:
                state.is_paused=True
                review['status']='returned'
                await c._emit_control_event('compression.returned','Equipment step returned. No removal dispatched.',
                    dict(run_id=rid,decision=review.get('decision'),error=review.get('error')))
    c._set_planning_handoff_task(asyncio.create_task(continuation()))
    return dict(ok=True,run_id=rid,test_no=req.test_no,status='admitted',pause_after_equipment=True)
