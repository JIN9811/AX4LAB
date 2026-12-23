"""Recover an already performed transfer using a late terminal result, never another start."""
from copy import deepcopy
from pathlib import Path
import stat
import json
import asyncio
from agents.core.guardian.agent import GuardianAgent
from agents.manipulation import terminal_receipt as tr
from agents.manipulation.startup_retry import _scope
from agents.manipulation.decision import _digest
from app.scene_recovery import inactive, idle, verify_gate, paths
from app.printer_wait_recovery import install_session, digest, _transcript_folder
from app.run_recovery import run_directory, claim_recovery
from experiments import transfer_mass
from orchestrator.state import Stage, Mode, OrchestratorState


def check(condition):
    if not condition:
        raise ValueError('Missing or inconsistent late transfer evidence')


def boundary(snapshot,plan,root,rid,final):
    run = run_directory(root,rid,exact_child=True)
    state = OrchestratorState.model_validate(deepcopy(snapshot['state']))
    m = state.run_metadata
    idle(state)
    check(state.run_id==rid and state.stage==Stage.GUARDIAN and state.mode==Mode.LIVE and state.is_paused
          and not snapshot['is_running'] and not snapshot['equipment_runtime']['execution']
          and not plan.get('is_planning_busy') and not m.get('equipment_result') and not m.get('transfer_mass')
          and not m.get('terminal_review') and not m.get('approval_blocked_stage')
          and not m.get('active_safety_sources') and m['printer_wait_recovery']['pause_before_equipment'] is True
          and state.current_experiment_spec['equipment_agentic_confirm_execute'] is False)
    transcript = Path(plan['transcript_path']).resolve()
    check(transcript.name=='live_planning_transcript.jsonl'
          and transcript.parent==_transcript_folder(root,rid,snapshot['state'],plan))
    record = m['mtc_execution']
    last = m['manipulation_result']
    pending = record['receipt']
    chain = m['scene_retry']
    check(record['status']==last['status']=='UNKNOWN' and tr.matches(pending,final)
          and record['robot_run_id']==last['robot_run_id']==final['id'] and last['error']==tr.LOST
          and last['preflight']['status']=='pass' and last['workflow']=='saved_mtc'
          and last['failure_code']=='MTC_EXECUTION_INCOMPLETE' and not last['ok']
          and record['mtc_task']==state.current_experiment_spec['mtc_task']==last['mtc_task']
          and record['confirm_live_execute'] is True and record['dry_run'] is False
          and chain['retry_session']==last['session_id'] and chain['scope']==_scope(state)
          and chain['decision']=='pending_guardian_review' and chain['source']==final['retry_of']
          and chain['approval']==final['retry_approval'] and chain['status']=='submitted')
    receipt = json.loads((run/'recovery/return_review.claim').read_text())
    check(all(receipt[k]==chain[k] for k in ('source','approval','empty_return_review','prior_review','resources')))
    rows = [x for line in (run/'workcell.jsonl').read_text().splitlines()
            if (x:=json.loads(line))['operation'] in ('transfer','measure','remove')]
    latest = rows[-1]
    check(len(rows)==6 and rows[-2]['id']==latest['id']==chain['replacement_step']
          and rows[-2]['status']=='running' and latest['operation']=='transfer' and latest['status']=='unknown'
          and latest['resources']==chain['resources'] and all(latest[k]==_scope(state)[k] for k in ('run_id','loop_id','specimen_id')))
    result = run/f'runtime/loops/loop-{state.loop_count+1:06d}/manipulation_agent/attempt-000003/result.json'
    archive = json.loads(result.read_text())
    check(archive['status']=='failed' and archive['data']['manipulation']==last
          and latest['manifest']==str(result.with_name('manifest.json').relative_to(run)))
    pressure = GuardianAgent._resolve_graph_gate_pressure(state)
    wait = m['guardian_recovery_wait']
    check(wait['status']=='waiting' and wait['action']=='recover' and pressure['active_gate_count']==3
          and not pressure['active_incident_count'] and wait['graph_gate_pressure']['active_gates']==pressure['active_gates'])
    for active,old in zip(pressure['active_gates'],[chain['prior_review']['prior_execution'],chain['prior_execution'],record],strict=True):
        gate = next((g for g in m['guardian_gates'] if g['gate_id']==active['gate_id']),None)
        verify_gate(gate,old['receipt']['error'])
    return state,run


def save(snapshot,plan,root,memory,rid,final,status,history):
    state,run = boundary(snapshot,plan,root,rid,final)
    rows = tr.frames(state,final,status,history)
    check(not (run/'recovery/terminal_review.json').exists())
    record = state.run_metadata['mtc_execution']
    record.update(status=final['status'],receipt=final)
    transfer_mass.seal(state,memory,rows[:3],rows[3:])
    mass = transfer_mass.require(state,memory)
    doc = dict(schema='terminal_review.v1',snapshot=snapshot,plan=plan,final=final,mass=mass,
               files=[digest(f) for f in paths(run,plan)])
    claim_recovery(run,'terminal_review.json',dict(body=doc,digest=_digest(doc)))
    return state


def load(root,memory,rid):
    run = run_directory(root,rid,exact_child=True)
    file = run/'recovery/terminal_review.json'
    check(file.resolve()==file and stat.S_IMODE(file.stat().st_mode)==0o600 and not file.with_suffix('.claim').exists())
    env = json.loads(file.read_text())
    doc = env['body']
    check(doc['schema']=='terminal_review.v1' and env['digest']==_digest(doc))
    plan,final = doc['plan'],doc['final']
    state,_ = boundary(doc['snapshot'],plan,root,rid,final)
    check(doc['files']==[digest(f) for f in paths(run,plan)])
    shadow = state.model_copy(deep=True)
    shadow.run_metadata['mtc_execution'].update(status='SUCCEEDED',receipt=final)
    shadow.run_metadata['transfer_mass']=doc['mass']
    transfer_mass.require(shadow,memory)
    m = state.run_metadata
    chain = m['scene_retry']
    m['terminal_review'] = dict(status='confirmed',receipt=final,mass=doc['mass'],prior=deepcopy(m['mtc_execution']),
        prior_result=deepcopy(m['manipulation_result']),scope=_scope(state),step=chain['replacement_step'],
        resources=chain['resources'],session=chain['retry_session'])
    return state,plan


async def restore(c,rid):
    from device_bridges.lerobot import saved_runs as bridge
    inactive(c)
    check(c._state.stage==Stage.IDLE)
    state,plan = load(c._deps.run_root,c._deps.agent_context.paths.memory_root,rid)
    record = state.run_metadata['mtc_execution']
    req = {k:record[k] for k in ('mtc_task','research','robot_run_id')}
    latest = (await bridge._request('GET','/runs','physical'))['runs']
    check(latest and latest[0]['id']==req['robot_run_id'])
    result = await bridge._call('status',req)
    health = await bridge._request('GET','/status','physical')
    b = health['backend']
    check(not health.get('active_run') and b['connected'] is True and b['busy'] is False
          and b['recovery_required'] is False and not b.get('attachment')
          and result==state.run_metadata['terminal_review']['receipt'])
    inactive(c)
    check(c._state.stage==Stage.IDLE)
    install_session(c,state,plan)
    return dict(ok=True,run_id=rid,status='held',robot_run_id=result['id'],actuation_performed=False)


async def finish(c,rid,ident):
    from app.resume_routing import execution_approval_hold
    from device_bridges.lerobot import saved_runs as bridge
    inactive(c)
    state=c._state
    m=state.run_metadata
    info=m.get('terminal_review') or {}
    check(state.run_id==rid and state.stage==Stage.GUARDIAN and state.is_paused
          and not execution_approval_hold(c) and info.get('status')=='confirmed'
          and ident==info['receipt']['id'] and not state.current_experiment_spec.get('equipment_agentic_confirm_execute'))
    if rejection:=await c._plc_service_start_rejection():
        return rejection
    health=await bridge._request('GET','/status','physical')
    b=health['backend']
    check(not health.get('active_run') and b['connected'] is True and b['ready'] is True
          and b['busy'] is False and not b.get('attachment') and b['recovery_required'] is False)
    latest=(await bridge._request('GET','/runs','physical'))['runs']
    check(latest and latest[0]['id']==ident and latest[0]['status']=='SUCCEEDED')
    saved,_=load(c._deps.run_root,c._deps.agent_context.paths.memory_root,rid)
    inactive(c)
    check(c._state is state and state.is_paused and state.stage==Stage.GUARDIAN and state.loop_count==saved.loop_count
          and state.current_experiment_spec==saved.current_experiment_spec and all(m.get(k)==saved.run_metadata.get(k)
              for k in ('terminal_review','mtc_execution','transfer_tare','guardian_gates','incident_records',
                        'guardian_recovery_wait','manipulation_result','scene_retry','printer_wait_recovery',
                        'manipulation_skill_attempts','equipment_result','runtime_graph','runtime_approvals')))
    run=run_directory(c._deps.run_root,rid,exact_child=True)
    claim_recovery(run,'terminal_review.claim',dict(robot_run_id=ident,session=info['session'],step=info['step']))
    async def continuation():
        try:
            idle(state)
            check(c._state is state and not c._active_safety_sources())
            state.is_paused=False
            spec=deepcopy(state.current_experiment_spec)
            with tr.admitted(state,info):
                result=await c._run_planning_loop_tail(spec,cycle_index=state.loop_count+1,
                         total_cycles=c._planning_cycle_limit(spec),resume_stage=Stage.MANIPULATION,
                         pause_before_equipment=True)
            info['decision']=result.get('decision')
            if info['decision']=='paused_before_equipment':
                m['printer_wait_recovery']['status']='paused_before_equipment'
        except Exception as exc:
            info['error']=f'{type(exc).__name__}: {exc}'
        finally:
            if c._state is state:
                state.is_paused=True
                await c._emit_control_event('terminal_review.returned','Transfer result review stopped before Equipment',
                    dict(run_id=rid,decision=info.get('decision'),error=info.get('error')))
    c._set_planning_handoff_task(asyncio.create_task(continuation()))
    return dict(ok=True,run_id=rid,robot_run_id=ident,status='reviewing_terminal_status',pause_before_equipment=True)
