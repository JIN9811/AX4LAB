"""Resume a verified QM file collection denied before the collector was dispatched."""
import asyncio
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4
import stat

from app import compression_recovery as cr
from app.compression_recovery import read,require,run_directory,digest,claim_recovery,inactive,idle
from app.qm_pointer_review import (authorization_scope,canonical_sha256,validate_skill_package,
    OrchestratorState,Stage,Mode,scope,matches,is_active,execution_approval_hold,_guardian_resume_hold,input_readiness)
from agents.equipment.qm100t_cycle import ORDER,Cycle
from orchestrator.module_tools import ModuleToolRegistryProxy
from utils.equipment_runtime_service import EquipmentRuntimeService

TOOL='equipment.pyautogui.collect_qm_raw_csv'


def blocked_call(state,payload):
    m=state.run_metadata
    old=m['module_runtime']['equipment']['tools']
    reason=f"Tool not allowed for stage=equipment: {TOOL}. allowed="+', '.join(sorted(old))
    records=[r for r in m['tool_call_records'] if r['tool']==TOOL]
    require(TOOL not in old and [r['status'] for r in records]==['requested','blocked']
            and records[0]['call_id']==records[1]['call_id'] and records[1]['result_ok'] is False
            and records[1]['failure_code']=='MODULE_TOOL_NOT_ALLOWED'
            and all(r['run_id']==state.run_id and r['experiment_id']==state.experiment_id
                    and r['loop_id']==state.loop_count and r['stage']=='equipment'
                    and r['payload_sha256']==ModuleToolRegistryProxy._tool_payload_digest(payload)
                    for r in records),'no exact pre-dispatch collection denial')
    gate=m['guardian_gates'][-1]
    pressure=cr.GuardianAgent._resolve_graph_gate_pressure(state)
    require(pressure['active_gate_count']==1 and not pressure['active_incident_count']
            and pressure['active_gates'][0]['gate_id']==gate['gate_id']
            and gate['decision']=='block' and gate['stage']=='equipment' and gate['phase']=='post'
            and gate['reason_code']=='MISSING_REQUIRED_INPUT' and gate['agent']=='equipment_agent'
            and gate['run_id']==state.run_id and gate['experiment_id']==state.experiment_id and gate['loop_id']==state.loop_count
            and not any(is_active(row) for row in m.get('hardware_alerts',[]))
            and all(a['severity'] in ('blocking','warning') for a in gate['alarms'])
            and [(a['reason_code'],a['source_path'],a['message']) for a in gate['alarms'] if a['severity']=='blocking']==[
                ('MISSING_REQUIRED_INPUT','payload','EQUIPMENT_WORKFLOW_REVIEW_REQUIRED'),
                ('QM_STEP_HELD','payload.equipment_skill_flow_execution','QM_STEP_HELD'),
                ('MISSING_REQUIRED_INPUT','payload.equipment_report.llm_workflow_review.decisions[1]',
                 'ValueError: decision could not be validated'),
                ('QM_STEP_HELD','payload.equipment_report.llm_workflow_review.decisions[1].evidence.execution.equipment_handoff',reason)],
            'different Guardian hold')
    return gate['gate_id'],records[1]['call_id'],reason


def verify(snapshot,plan,root,memory,rid,found):
    run=run_directory(root,rid,exact_child=True)
    folder=run/'recovery'
    state=OrchestratorState.model_validate(deepcopy(snapshot['state']))
    idle(state)
    m=state.run_metadata
    spec=state.current_experiment_spec
    trial=spec['qm100t_trial']
    profile=trial['profile_id']
    specimen=spec['specimen_id']
    require(state.mode==Mode.LIVE and state.run_id==rid and state.stage==Stage.GUARDIAN and state.is_paused
            and not snapshot['is_running'] and not plan.get('is_planning_busy') and not (folder/'qm_collection.claim').exists()
            and not any(m.get(k) for k in ('qm_collection_review','approval_blocked_stage','active_safety_sources',
               'operator_followup_queue','utm_clear_execution','equipment_result','orchestrator_pending_handoff'))
            and not spec.get('qm100t_retry') and spec['equipment_agentic_confirm_execute'] is True
            and cr.planned_trial(state,spec,trial)==trial
            and authorization_scope(state)==m['orchestrator_observation_task']['authorization']
            and Path(plan['transcript_path']).resolve().parent==cr._transcript_folder(root,rid,snapshot['state'],plan),
            'not the held live trial')
    approval=read(folder/'qm_pointer.claim')
    prior=m['qm_pointer_review']
    initial=read(folder/'qm_pointer.json')
    prev=initial['body']['snapshot']['state']
    require(initial['digest']==cr._digest(initial['body']) and prev['current_experiment_spec']==spec
            and prev['experiment_id']==state.experiment_id and prev['run_id']==rid
            and approval['run_id']==rid and all(prior[k]==v for k,v in approval.items())
            and prior['status']=='returned' and prior['decision']=='equipment_review_required'
            and prior['proof']['trial']==trial and matches(state,prior['proof'])
            and prior['proof']['attempt_id']==m['equipment_explicit_restart']['attempt_id']
            and cr.transfer_mass.require(state,memory)['sha256']==m['compression_review']['proof']['mass'],
            'changed pointer retry or mass')
    agent=run/f'runtime/loops/loop-{state.loop_count+1:06d}/equipment_agent'
    attempt=agent/'attempt-000002'
    require(sorted(agent.glob('attempt-*'))==[agent/'attempt-000001',attempt],'later equipment attempt')
    result=read(attempt/'result.json')
    flow=result['data']['equipment_skill_flow_execution']
    rt=memory/'equipment_runtime'
    workflow=result['data']['equipment_workflow_execution_id']
    owner=EquipmentRuntimeService(rt/'workflow_decisions').get(workflow)
    cp=owner['checkpoint']
    fid=cp['flow_execution_id']
    require(result['status']=='failed' and workflow==m['equipment_agent_payload']['equipment_workflow_execution_id']
            and flow==m['equipment_agent_payload']['equipment_skill_flow_execution']==read(rt/'equipment_skill_flow_latest'/(profile+'.json'))
            and flow['run_id']==rid and flow['flow_execution_id']==fid and flow['status']=='blocked'
            and flow['terminal']=='__blocked__' and flow['failure_code']=='QM_STEP_HELD'
            and owner['lifecycle']=='ESCALATED' and owner['workflow_result']['success'] is False
            and owner['identity']==dict(run_id=rid,experiment_id=state.experiment_id,specimen_id=specimen,
                  sequence_id=f"stacked-loop-{state.loop_count}-restart-"+prior['proof']['attempt_id'])
            and owner['metadata']['runtime_mode']=='live' and owner['metadata']['profile_id']==profile
            and cp['workflow_execution_id']==workflow and cp['execution_settings']['execution_mode']=='skill_flow'
            and cp['next_index']==11 and not cp['saved_csv_result']
            and cp['transitions']==flow['transitions'][:-1]
            and [(r['block_id'],r['success']) for r in cp['transitions'] if r['phase']=='skill']==[(k,True) for k in ORDER[:11]],
            'not the first collection interruption')
    pairs=[(r['event'],r['payload']['data']) for line in (attempt/'events.jsonl').read_text().splitlines()
           if (r:=cr.json.loads(line))['event'] in ('tool_started','tool_result')
           and r['payload']['tool']!='equipment.pyautogui.screenshot']
    require([e for e,_ in pairs]==['tool_started','tool_result']*12,'uncertain command history')
    worker=prior['proof']['receipt']['worker_id']
    values=cr.trial_values(trial['parameters'],trial['test_no'])
    store=EquipmentRuntimeService(rt)
    related={f.parent.name for f in (rt/'executions').glob('*/state.json') if read(f)['identity']['run_id']==rid}
    expected={prior['proof']['receipt']['skill_execution_id']}
    receipts=[]
    for i,key in enumerate(ORDER[:12]):
        req,res=pairs[i*2][1],pairs[i*2+1][1]
        skill=store.get(req['equipment_skill_execution_id'])
        command,_=store.claim_dispatch(run_id=rid,specimen_id=specimen,sequence_id='qm-cycle-'+key,profile_id=profile,
                    mode='live',command=dict(program_id=key,trial=canonical_sha256(trial)),lookup_only=True)
        require(command is not None and command['lifecycle']==('COMPLETED' if i<11 else 'EFFECT_UNKNOWN')
                and skill['lifecycle']=='COMPLETED' and skill['worker']['worker_id']==worker
                and skill['identity']['run_id']==rid and skill['identity']['specimen_id']==specimen
                and skill['identity']['sequence_id']==f'{fid}-{key}-{i}'
                and skill['mode']==req['runtime_mode']==res['mode']=='live' and req['workflow_execution_id']==workflow
                and req['runtime_values']==values and req['bridge_id']==worker and matches(state,req)
                and req['equipment_profile_id']==skill['profile_id']==profile and req['experiment_id']==state.experiment_id
                and req['program_id']==res['program_id']==key+'_'+skill['execution_ref']['version'].replace('.','_')+'_segment_001'
                and req['sequence_id']==res['sequence_id']==skill['execution_id']+'-segment-001'
                and res['ok'] is True and res['status']=='completed' and res['bridge_url']==prior['proof']['bridge_url'],
                'incomplete or changed receipt '+key)
        if i<11:
            completion=command['completion']
            require(completion['status']=='skill_step_complete' and completion['experiment_id']==state.experiment_id
                    and completion['test_no']==values['test_no'] and completion['sample_no']==values['sample_no'],
                    'wrong dispatch completion')
        expected.update((skill['execution_id'],command['execution_id']))
        receipts.append(command)
    require(related==expected and receipts[-1]==snapshot['equipment_runtime']['execution']
            and not receipts[-1].get('recovery'),'unexpected dispatch')
    zero=receipts[5]['completion']['zero_verification']
    samples=zero['samples']
    approach=samples[-1]['values']['disp2']
    require(zero['verified'] is True and len(samples)>=3 and all(
        s['units']['load']=='kgf' and s['units']['disp2']=='mm' and abs(s['values']['load'])<=.1
        and abs(s['values']['disp2']-approach)<=.1 and s['values']['load_range']==trial['parameters']['load_range_kgf']
        for s in samples),'missing approach position')
    started=pairs[13][1]['worker_started_at_unix']
    identity=dict(test_no=values['test_no'],sample_no=values['sample_no'])
    file=found.get('file',{})
    require(found.get('ok') is True and found['status']=='found' and found['identity']==identity
            and file['name']=='Compression_{test_no}_{sample_no}.csv'.format(**identity)
            and file['size_bytes']>0 and started<=file['modified_unix']<=pairs[23][1]['worker_started_at_unix'],
            'not the original result file')
    payload=dict(runtime_mode='live',run_id=rid,equipment_profile_id=profile,bridge_id=worker,
                 specimen_id=specimen,test_type='Compression',not_before_unix=started,**identity)
    gate,call_id,reason=blocked_call(state,payload)
    last=flow['transitions'][-1]
    require(last['block_id']==ORDER[11] and last['success'] is False and last['summary']==reason,'different failure')
    key,_=cr._identity(state)
    rows=[r for l in (run/'workcell.jsonl').read_text().splitlines()
          if (r:=cr.json.loads(l))['operation'] in ('measure','remove')]
    with cr.Workcell(memory).transaction() as db:
        steps={tuple(row) for row in db.execute("SELECT id,operation,status,session FROM cell_steps WHERE owner=? AND operation!='transfer'",(key,))}
        held=sorted(row[0] for row in db.execute("SELECT resource FROM cell_owners WHERE owner=?",(key,)))
    require([r['status'] for r in rows]==['running','unknown']*2 and all(matches(state,r) and r['operation']=='measure' for r in rows)
            and rows[0]['id']==rows[1]['id'] and rows[2]['id']==rows[3]['id'] and rows[3]==m['workcell']
            and steps=={(rows[0]['id'],'measure','superseded',prior['proof']['workflow']),(rows[2]['id'],'measure','unknown',workflow)}
            and held==m['terminal_review']['resources'],'workcell changed')
    from agents.equipment.qm_collection_resume import verify_tail
    programs=verify_tail(memory,worker,profile)
    files=[*cr.paths(run,plan),folder/'qm_pointer.claim',folder/'qm_pointer.json',attempt/'result.json',
           attempt/'manifest.json',attempt/'events.jsonl']
    return state,dict(**scope(state),trial=trial,workflow=workflow,worker=worker,checkpoint=cp,started=started,
        claim=receipts[-1]['execution_id'],gate=gate,call_id=call_id,payload=payload,approach=approach,
        found=found,bridge_url=prior['proof']['bridge_url'],programs=programs,files=[digest(f) for f in files],
        receipt_hash=canonical_sha256(receipts),owner_hash=canonical_sha256(owner))


def save(snapshot,plan,root,memory,rid,found):
    _,proof=verify(snapshot,plan,root,memory,rid,found)
    body=dict(schema='qm_collection.v1',snapshot=snapshot,plan=plan,found=found,proof=proof)
    claim_recovery(run_directory(root,rid,exact_child=True),'qm_collection.json',dict(body=body,digest=cr._digest(body)))
    return proof


def load(root,memory,rid):
    f=run_directory(root,rid,exact_child=True)/'recovery/qm_collection.json'
    require(f.resolve()==f and stat.S_IMODE(f.stat().st_mode)==0o600,'private checkpoint required')
    env=read(f)
    body=env['body']
    require(body['schema']=='qm_collection.v1' and env['digest']==cr._digest(body),'invalid checkpoint')
    state,proof=verify(body['snapshot'],body['plan'],root,memory,rid,body['found'])
    require(proof==body['proof'],'evidence changed')
    return state,body['plan'],proof


async def verify_stationary_workflow(record):
    """Match the archived transfer and exclude concurrent work. Never grant motion readiness."""
    from device_bridges.lerobot import saved_runs as robot
    req={k:record[k] for k in ('mtc_task','research','robot_run_id')}
    runs=(await robot._request('GET','/runs','physical'))['runs']
    require(runs and runs[0]['id']==req['robot_run_id'] and runs[0]['status']=='SUCCEEDED'
            and await robot._call('status',req)==record['receipt'],'terminal transfer receipt changed')
    health=await robot._request('GET','/status','physical')
    b=health['backend']
    require(not health.get('active_run') and b['busy'] is False and b['connected'] is True
            and b['recovery_required'] is False and not b.get('attachment')
            and b['environment']=='physical' and b['mode']=='planning','concurrent robot operation or recovery')
    return {'robot_ready':b.get('ready') is True,'robot_motion_authorized':False,
            'robot_run_id':req['robot_run_id'],'backend_message':str(b.get('message') or '')[:240]}


async def restore(c,rid):
    inactive(c)
    require(c._state.stage==Stage.IDLE,'fresh controller required')
    state,plan,proof=load(c._deps.run_root,c._deps.agent_context.paths.memory_root,rid)
    robot=await verify_stationary_workflow(state.run_metadata['mtc_execution'])
    inactive(c)
    require(c._state.stage==Stage.IDLE,'controller changed')
    cr.install_session(c,state,plan)
    return dict(ok=True,status='held',run_id=rid,test_no=proof['trial']['test_no'],
                source_execution_id=proof['workflow'],actuation_performed=False,robot=robot)


def check_file(bridge,proof):
    payload=dict(runtime_mode='live',force_live_bridge=True,bridge_id=proof['worker'],
                 equipment_profile_id=proof['trial']['profile_id'])
    health=bridge.health(payload)
    require(input_readiness(health)['ok'] and health['auth']['authenticated'] is True
            and health['status']=='ready' and health['bridge_url']==proof['bridge_url'],'check QM input desktop')
    pinned=bridge.pin_computer_use_transport(payload)
    found=pinned._live_post('equipment.pyautogui.raw_search','/raw-data/search',proof['found']['identity'])
    expected = proof['found']['file']
    if proof.get("receipts"):
        # This result is already pulled and digest-checked. Search returns a
        # metadata projection, never a reason to recollect or regenerate a CSV.
        same = (found.get("status") == "found" and set(expected) == {"name", "size_bytes"}
                and all(found["file"].get(k) == v for k, v in expected.items()))
    else:
        same = found['file'] == expected
    require(found['ok'] is True and same and found['identity']==proof['found']['identity']
            and found['bridge_url']==health['bridge_url'],'original raw file changed')


def prepare_review(state,proof,returned,now):
    m=state.run_metadata
    gate,call_id,_=blocked_call(state,proof['payload'])
    require(gate==proof['gate'] and call_id==proof['call_id'] and returned<proof['approach']-.1,'review mismatch')
    proof.update(attempt_id=uuid4().hex,returned_position=returned)
    evidence=dict(source_execution_id=proof['workflow'],call_id=call_id,test_no=proof['trial']['test_no'],
                  permission=TOOL,first_block=ORDER[11])
    m['guardian_gates'][-1]['audit_log'].update(lifecycle='resolved',resolved_by=proof['attempt_id'],resolved_at=now,
        resolution='collection_permission_restored_for_reviewed_read_only_tail',resolution_evidence=evidence)
    pressure=cr.GuardianAgent._resolve_graph_gate_pressure(state)
    require(pressure['status']!='fail' and not pressure['active_gate_count'] and not pressure['active_incident_count'],
            'remaining Guardian hold')
    m['equipment_explicit_restart']=dict(**scope(state),kind='qm_collection_only',requested_by='operator',
        source_execution_id=proof['workflow'],attempt_id=proof['attempt_id'])
    m['qm_collection_review']=dict(status='claimed',confirmed_at=now,evidence=evidence,pressure=pressure,
                                  attempt_id=proof['attempt_id'],returned_position=returned,approach=proof['approach'])


async def start(c,rid,req,services):
    from agents.equipment import qm_collection_resume as resume
    inactive(c)
    root=c._deps.run_root
    ctx=c._deps.agent_context
    state=c._state
    saved,_,proof=load(root,ctx.paths.memory_root,rid)
    trial=proof['trial']
    require(state==saved and not execution_approval_hold(c) and req.confirm_collection_only is True
            and req.test_no==trial['test_no'] and req.source_execution_id==proof['workflow']
            and req.specimen_id==proof['specimen_id'] and req.flow_digest==trial['flow_digest']
            and not c._is_planning_test_spec(state.current_experiment_spec),'exact collection-only request required')
    c._run_owner_catalog()
    tools=c._execution_module_configs['equipment']['tools']
    require(TOOL in tools and TOOL in ctx.tools.list_tools()
            and sorted(tools)==sorted([*state.run_metadata['module_runtime']['equipment']['tools'],TOOL]),
            'unexpected equipment module permissions')
    profile=trial['profile_id']
    flow=services._equipment_skill_flow_payload(profile,requested_run_id=rid)
    cr.check_flow(flow['flow'])
    require(flow['readiness']['ready'] is True and flow['workspace_settings']['execution_mode']=='skill_flow'
            and flow['execution']==state.run_metadata['equipment_agent_payload']['equipment_skill_flow_execution']
            and cr.flow_digest(flow['flow'])==trial['flow_digest']
            and all(b['skill']['skill_version']=='0.5.0' for b in flow['flow']['blocks'][11:]),'collection flow changed')
    robot=await verify_stationary_workflow(saved.run_metadata['mtc_execution'])
    await asyncio.to_thread(check_file,services._equipment_bridge_for_profile(profile),proof)
    reader=ctx.tools.resource('equipment.qm100t_measurement_reader')(dict(runtime_mode='live',
        equipment_profile_id=profile,force_live_bridge=True,bridge_id=proof['worker']))
    import time
    cycle=Cycle(saved,flow['flow'],reader,None,None)
    returned=await cycle.settled(time.time(),stable_s=3,timeout_s=10)
    reading=await cycle.read()
    require(abs(reading['values']['load'])<=.1 and abs(reading['values']['disp2']-returned)<=.1
            and abs(returned-saved.run_metadata['qm_pointer_review']['measurement']['values']['disp2'])<=.1,
            'no matching unloaded return')
    if rejection:=await c._plc_service_start_rejection():
        return rejection
    inactive(c)
    require(c._state is state and state==saved and not execution_approval_hold(c),'held state changed')
    now=datetime.now(timezone.utc).isoformat()
    proof['robot']=robot
    prepare_review(saved,proof,returned,now)
    saved.run_metadata['qm_collection_review']['robot']=robot
    claim_recovery(run_directory(root,rid,exact_child=True),'qm_collection.claim',
                   dict(run_id=rid,confirmed_at=now,operator=req.model_dump(),measurement=reading,proof=proof))
    state.run_metadata=saved.run_metadata
    review=state.run_metadata['qm_collection_review']

    async def continuation():
        try:
            idle(state)
            require(c._state is state and state.stage==Stage.GUARDIAN and state.is_paused
                    and not c._active_safety_sources() and not _guardian_resume_hold(c)
                    and state.current_experiment_spec==saved.current_experiment_spec,'hold changed')
            spec=deepcopy(state.current_experiment_spec)
            review['status']='submitted'
            state.is_paused=False
            with resume.admitted(state,proof):
                result=await c._run_planning_loop_tail(spec,cycle_index=state.loop_count+1,
                       total_cycles=c._planning_cycle_limit(spec),resume_stage=Stage.EQUIPMENT,pause_after_equipment=True)
            review['decision']=result['decision']
        except Exception as exc:
            review['error']=f'{type(exc).__name__}: {exc}'
        finally:
            if c._state is state:
                state.is_paused=True
                review['status']='returned'
                await c._emit_control_event('qm_collection.returned','QM collection review returned. No removal dispatched.',
                       dict(run_id=rid,decision=review.get('decision'),error=review.get('error')))
    c._set_planning_handoff_task(asyncio.create_task(continuation()))
    return dict(ok=True,status='collection_only',run_id=rid,test_no=req.test_no,pause_after_equipment=True)
