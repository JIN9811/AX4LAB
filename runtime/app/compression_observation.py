"""Resume an admitted QM entry still waiting for a new placement observation."""
import asyncio
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
import stat

from app import compression_recovery as cr
from app.compression_recovery import require, read, digest, idle, inactive, run_directory, claim_recovery
from app.resume_routing import _guardian_resume_hold
from orchestrator.handoff_boundary import authorization_scope
from orchestrator.state import Stage, Mode, OrchestratorState
from utils.utm_clear_cycle import scope, matches


def refresh_action(state):
    m = state.run_metadata
    held = m['orchestrator_observation_refresh']
    task = m['orchestrator_observation_task']
    ids = dict(run_id=state.run_id,loop=state.loop_count,specimen_id=state.current_experiment_spec['specimen_id'])
    require(state.stage==Stage.EQUIPMENT and state.mode==Mode.LIVE and held['status']=='waiting'
            and held['kind']=='entry' and held['held_stage']=='equipment' and held['action']=='refresh_observation'
            and held['scope']==ids==task['scope'] and held['held_checkpoint']==task['checkpoint']==m['orchestrator_waiting_entry']
            and not any(m.get(k) for k in ('orchestrator_pending_handoff','equipment_result','utm_clear_execution',
                                            'equipment_explicit_restart','equipment_workflow_execution_id')),
            'not an unexecuted observation hold')
    current = authorization_scope(state)
    require(current['specimen']['equipment_agentic_confirm_execute'] is True,'execution not confirmed')
    current['specimen']['equipment_agentic_confirm_execute']=False
    require(current==task['authorization'],'observation inputs changed outside the reviewed execution permission')
    return dict(action='refresh_observation',held_checkpoint=held['held_checkpoint'],**ids)


def verify(snapshot,plan,root,memory,rid):
    from app.routes.run_recovery import CompressionApproval
    run = run_directory(root,rid,exact_child=True)
    folder = run/'recovery'
    state = OrchestratorState.model_validate(deepcopy(snapshot['state']))
    idle(state)
    m = state.run_metadata
    require(not (folder/'compression_observation.claim').exists() and state.run_id==rid and state.is_paused
            and not snapshot['is_running'] and not snapshot['equipment_runtime']['execution']
            and not plan.get('is_planning_busy') and not m.get('active_safety_sources')
            and not m.get('approval_blocked_stage') and not m.get('operator_followup_queue')
            and not m.get('compression_observation') and not (run/f'runtime/loops/loop-{state.loop_count+1:06d}/equipment_agent').exists(),
            'unexpected execution or outstanding request')
    refresh_action(state)
    prior = read(folder/'compression.json')
    approval = read(folder/'compression.claim')
    review = m['compression_review']
    proof = approval['proof']
    require(prior['digest']==cr._digest(prior['body']) and prior['body']['files']==proof['files']
            and approval['run_id']==rid and review['status']=='returned' and not review.get('error')
            and review['decision']=='equipment_review_required' and review['proof']==proof
            and all(approval[k]==review[k] for k in ('operator','pressure','confirmed_at'))
            and plan['planning_session_id']==prior['body']['plan']['planning_session_id']
            and plan['transcript_path']==prior['body']['plan']['transcript_path'],'claim or session changed')
    cr.check_approval(CompressionApproval.model_validate(approval['operator']),proof)
    old = OrchestratorState.model_validate(prior['body']['snapshot']['state'])
    require(state.current_experiment_spec==dict(old.current_experiment_spec,equipment_agentic_confirm_execute=True)
            and cr.planned_trial(state,state.current_experiment_spec,proof['trial'])==proof['trial']
            and old.run_id==rid and old.experiment_id==state.experiment_id and old.loop_count==state.loop_count
            and all(m.get(k)==old.run_metadata.get(k) for k in ('terminal_review','scene_retry','mtc_execution',
                'manipulation_result','robot_task_result','utm_verifications','transfer_mass','orchestrator_observation_task',
                'runtime_approvals','planning_cycle_contract','runtime_graph','specimen_result','printer_wait_recovery')),
            'experiment or specimen changed')
    files = cr.results(run,state.loop_count)
    cr.transfer_history(run,old,memory,[read(f) for f in files])
    cr.resolve(old,proof)
    gates = m['guardian_gates']
    require(gates[:-2]==old.run_metadata['guardian_gates']
            and [(g['stage'],g['phase']) for g in gates[-2:]]==[('runtime','pre_run'),('equipment','pre')]
            and all(g['decision'] in ('allow','allow_with_warning') and g['run_id']==rid for g in gates[-2:])
            and cr.GuardianAgent._resolve_graph_gate_pressure(state)['status']!='fail'
            and cr.transfer_mass.require(state,memory)['sha256']==proof['mass']
            and cr.placement_context(state,m['terminal_review']['session']),'previous placement or Guardian changed')
    files.extend([*cr.paths(run,plan),Path(m['utm_verifications']['verification_1']['artifact']['path']),folder/'printer_wait.json'])
    for name in ('scene_review','return_review','terminal_review','compression'):
        files.extend(folder/(name+suffix) for suffix in ('.json','.claim'))
    hashes = [digest(f) for f in files]
    # The first admission appended Guardian events and transcript entries only.
    require(hashes[:6]==proof['files'][:6] and hashes[8:-2]==proof['files'][8:],'prior evidence changed')
    return state,hashes


def save(snapshot,plan,root,memory,rid):
    state,files = verify(snapshot,plan,root,memory,rid)
    doc = dict(schema='compression_observation.v1',snapshot=snapshot,plan=plan,files=files)
    claim_recovery(run_directory(root,rid,exact_child=True),'compression_observation.json',
                   dict(body=doc,digest=cr._digest(doc)))
    return refresh_action(state)


def load(root,memory,rid):
    file = run_directory(root,rid,exact_child=True)/'recovery/compression_observation.json'
    require(file.resolve()==file and stat.S_IMODE(file.stat().st_mode)==0o600,'private checkpoint required')
    env = read(file)
    doc = env['body']
    require(doc['schema']=='compression_observation.v1' and env['digest']==cr._digest(doc),'invalid checkpoint')
    state,files = verify(doc['snapshot'],doc['plan'],root,memory,rid)
    require(files==doc['files'],'checkpoint files changed')
    return state,doc['plan']


async def restore(c,rid):
    inactive(c)
    require(c._state.stage==Stage.IDLE,'idle controller required')
    state,plan = load(c._deps.run_root,c._deps.agent_context.paths.memory_root,rid)
    await cr.robot_idle(state.run_metadata['mtc_execution'])
    inactive(c)
    require(c._state.stage==Stage.IDLE,'controller state changed')
    cr.install_session(c,state,plan)
    return dict(ok=True,status='held',run_id=rid,request=refresh_action(state),actuation_performed=False)


async def recapture(c,loop,followup_id):
    """One routing step consumes the ORC request, then one Vision step, no robot step."""
    state = c._state
    m = state.run_metadata
    record = m['compression_observation']
    task = refresh_action(state)
    queue = m['operator_followup_queue']
    require(len(queue)==1 and queue[0]['followup_id']==followup_id
            and queue[0]['orchestrator_action']==task and queue[0]['status']=='queued'
            and record['followup_id']==followup_id and not state.is_paused,'missing observation request')
    await loop.step()
    idle(state)
    held = m['orchestrator_observation_refresh']
    require(c._state is state and not state.is_paused and state.stage==Stage.VISION
            and held['status']=='admitted' and held['followup_id']==followup_id
            and not m.get('equipment_result') and not m.get('utm_clear_execution')
            and not c._active_safety_sources() and not _guardian_resume_hold(c),'fresh observation not admitted')
    original = m['utm_verifications']['verification_1']
    session = original['artifact']['session_id']
    require(original['confirmed'] is True and cr.placement_context(state,session)
            and m['manipulation_result']['rollout_stop']['status']=='STOPPED'
            and m['manipulation_result']['rollout_stop']['session_id']==session,'missing stopped placement')
    # Preserve the first signal. Ask the usual saved-MTC Vision owner to recheck the same release.
    record.update(status='observing',previous_verification=deepcopy(original),
                  previous_handoff={k:deepcopy(m[k]) for k in ('manipulation_result','robot_task_result')})
    del m['utm_verifications']['verification_1']
    for key in ('manipulation_result','robot_task_result'):
        m[key].update(handoff_status='needs_post_place_vision',completion_status='stopped_pending_visual_review')
    from agents.vision.agent import VisionAgent
    require(VisionAgent._post_manipulation_completion_requested(state),'placement route required')
    await loop.step()
    idle(state)
    require(c._state is state and not state.is_paused and state.stage==Stage.EQUIPMENT
            and not m.get('orchestrator_pending_handoff') and not m.get('orchestrator_waiting_entry')
            and not m.get('equipment_result') and not m.get('utm_clear_execution')
            and not _guardian_resume_hold(c),'Vision did not return to equipment')
    current = m['utm_verifications']['verification_1']
    image = current['artifact']
    evidence = current['evidence']
    gate = m['guardian_gates'][-1]
    require(current['confirmed'] is True and matches(state,image) and matches(state,evidence)
            and image['detected'] is True and image['session_id']==session==evidence['session_id']
            and image['observation_id']!=original['artifact']['observation_id']
            and image['frame_id']!=original['artifact']['frame_id'] and image['status']=='stored'
            and datetime.fromisoformat(current['captured_at'])>=datetime.fromisoformat(record['requested_at'])
            and Path(image['path']).is_file() and not evidence.get('virtualized')
            and evidence['vision_decision']['status']=='accepted' and evidence['manipulation_result_decision']['status']=='accepted'
            and m['manipulation_result']['handoff_status']=='ready_for_equipment'
            and m['manipulation_result']['completion_status']=='verified_complete'
            and cr.placement_context(state,session) and gate['stage']=='vision' and gate['phase']=='post'
            and gate['ok_for_next_stage'] is True and gate['decision'] in ('allow','allow_with_warning')
            and m['orchestrator_observation_task']['authorization']==authorization_scope(state),
            'new live placement proof required')
    await cr.robot_idle(m['mtc_execution'])
    rejection = await c._plc_service_start_rejection()
    idle(state)
    require(not rejection and not c._active_safety_sources() and c._state is state
            and state.stage==Stage.EQUIPMENT and not state.is_paused and not _guardian_resume_hold(c)
            and m['orchestrator_observation_task']['authorization']==authorization_scope(state)
            and state.current_experiment_spec['qm100t_trial']==m['compression_review']['proof']['trial'],
            'equipment entry changed')
    record.update(status='verified',observation_id=image['observation_id'],gate_id=gate['gate_id'])


async def start(c,rid,req,flow_reader):
    inactive(c)
    state = c._state
    root = c._deps.run_root
    saved,_ = load(root,c._deps.agent_context.paths.memory_root,rid)
    require(state==saved and not _guardian_resume_hold(c),'held state changed')
    action = refresh_action(state)
    review = state.run_metadata['compression_review']
    cr.check_approval(req,review['proof'])
    require(req.held_checkpoint==action['held_checkpoint'] and req.request_fresh_placement is True
            and req.model_dump(exclude={'request_fresh_placement','held_checkpoint'})==review['operator'],
            'confirm the exact fresh observation request')
    await cr.robot_idle(state.run_metadata['mtc_execution'])
    if rejection:=await c._plc_service_start_rejection():
        return rejection
    flow = flow_reader(req.profile_id,requested_run_id=rid)
    cr.check_flow(flow['flow'])
    require(flow['workspace_settings']['execution_mode']=='skill_flow' and flow['readiness']['ready'] is True
            and not flow['execution'] and cr.flow_digest(flow['flow'])==req.flow_digest,'flow already used or changed')
    inactive(c)
    require(c._state is state and state==saved and not _guardian_resume_hold(c)
            and not c._is_planning_test_spec(state.current_experiment_spec),'approval or safety state changed')
    pending = c._planning_pending_request()
    require(pending and pending['kind']=='refresh_observation' and pending['pending_id']==req.held_checkpoint,
            'no matching pending request')
    record = dict(run_id=rid,requested_at=datetime.now(timezone.utc).isoformat(),action=action,
                  request=req.model_dump(),status='claimed')
    claim_recovery(run_directory(root,rid,exact_child=True),'compression_observation.claim',record)
    state.run_metadata['compression_observation']=record

    async def continuation():
        try:
            reply = await c._queue_runtime_operator_followup(message='UTM 안착 재촬영 요청, 기존 실험 루프로 압축시험 계속',
                    goal=state.active_goal,constraints=dict(orchestrator_action=action),session_id=c._planning_session_id)
            record.update(status='queued',followup_id=reply['followup_id'])
            idle(state)
            require(c._state is state and state.is_paused and refresh_action(state)==action
                    and not c._active_safety_sources() and not _guardian_resume_hold(c),'held entry changed')
            spec = deepcopy(state.current_experiment_spec)
            state.is_paused=False
            result=await c._run_planning_loop_tail(spec,cycle_index=state.loop_count+1,
                    total_cycles=c._planning_cycle_limit(spec),resume_stage=Stage.EQUIPMENT,
                    pause_after_equipment=True,placement_followup=reply['followup_id'])
            record['decision']=result['decision']
        except Exception as exc:
            record['error']=f'{type(exc).__name__}: {exc}'
        finally:
            if c._state is state:
                state.is_paused=True
                record['returned']=True
                await c._emit_control_event('compression_observation.returned','Observation and equipment continuation ended.',
                      dict(run_id=rid,decision=record.get('decision'),error=record.get('error')))
    c._set_planning_handoff_task(asyncio.create_task(continuation()))
    return dict(ok=True,run_id=rid,test_no=req.test_no,status='requested_observation',pause_after_equipment=True)
