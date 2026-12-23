"""One-use QM recovery after the worker rejected the first pointer move, before any clicks."""
import asyncio
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
import stat
from uuid import uuid4

from agents.equipment import qm_pointer
from app import compression_recovery as cr
from app.compression_recovery import require,read,run_directory,claim_recovery,inactive,idle,digest
from app.resume_routing import _guardian_resume_hold,execution_approval_hold
from device_bridges.windows_pyautogui.qm_input import TITLE,input_readiness
from orchestrator.handoff_boundary import authorization_scope
from orchestrator.state import OrchestratorState,Stage,Mode
from utils.equipment_runtime_service import EquipmentRuntimeService
from utils.equipment_skill_runtime import canonical_sha256,validate_skill_package
from utils.hardware_alert_lifecycle import is_active
from utils.utm_clear_cycle import scope,matches

SKILL='qm100t_prepare_specimen'
PROGRAM='qm100t_prepare_specimen_0_5_8_segment_001'
FAILURE='PYAUTOGUI_POINTER_DELIVERY_FAILED'
MESSAGE='Pointer did not reach the resolved target; no click was sent.'


def command_pair(events):
    pairs = [row for row in events if row.get('event') in ('tool_started','tool_result')
             and row['payload']['tool']!='equipment.pyautogui.screenshot']
    require([(e['event'],e['payload']['tool']) for e in pairs]==[
        ('tool_started','equipment.pyautogui.run'),('tool_result','equipment.pyautogui.run')],'ambiguous device calls')
    return tuple(e['payload']['data'] for e in pairs)


def no_click(request,result,audit):
    trace = result['step_trace']
    require(result['mode']=='live' and result['ok'] is False and result['status']=='blocked'
            and result['failure_code']==FAILURE and result['message']==MESSAGE
            and result['target_coordinate']!=result['observed_coordinate']
            and result['sequence_id']==request['sequence_id'] and result['program_id']==request['program_id']==PROGRAM
            and [(e['step'],e['status']) for e in trace]==[('CONNECT','ok'),('HEALTH','ok'),
                ('SEQ_1_FOCUS_WINDOW','ok'),('SEQ_2_WAIT_UNTIL_IMAGE','ok'),
                ('POINTER_MOVE_RECOVERY','blocked'),('SEQ_3_CLICK','blocked')]
            and trace[-1]['detail']==MESSAGE and 'application via image' in trace[3]['detail']
            and input_readiness(dict(ok=True,mode='live',desktop_input=result['desktop_input'])).get('failure_code')
                =='QM_WINDOWS_INPUT_LEVEL_MISMATCH','no exact initial pointer rejection')
    events = audit['events']
    require(audit['ok'] is True and audit['tool']=='equipment.pyautogui.request_log' and audit['mode']=='live' and audit['bridge_url']==result['bridge_url']
            and len(events)==2 and [e['audit_kind'] for e in events]==['execute_payload','execute_result']
            and events[0]['simulate_utm_protocol'] is False and events[1]['result_ok'] is False
            and events[1]['result_status']=='blocked' and events[1]['failure_code']==FAILURE
            and all(e['auth_ok'] is True and e['method']=='POST' and e['path']=='/execute'
                    and all(e[k]==request[k] for k in ('program_id','run_id','sequence_id','specimen_id')) for e in events),
            'incomplete or ambiguous worker audit')
    return events


def failed_gates(state):
    m = state.run_metadata
    pressure = cr.GuardianAgent._resolve_graph_gate_pressure(state)
    first,last = m['guardian_gates'][-2:]
    ids = [first['gate_id'],last['gate_id']]
    require(pressure['active_gate_count']==2 and not pressure['active_incident_count']
            and [a['gate_id'] for a in pressure['active_gates']]==ids
            and all(a['severity'] in ('blocking','warning') for gate in (first,last) for a in gate['alarms'])
            and all(g['run_id']==state.run_id and g['experiment_id']==state.experiment_id
                    and g['loop_id']==state.loop_count and g['stage']=='equipment' and g['agent']=='equipment_agent'
                    and g['decision']=='block' for g in (first,last))
            and first['phase']=='action' and first['action']=='post_tool_call' and first['tool']=='equipment.pyautogui.run'
            and first['reason_code']=='UTM_MACRO_MISMATCH' and last['phase']=='post'
            and last['reason_code']=='MISSING_REQUIRED_INPUT'
            and not any(is_active(row) for row in m.get('hardware_alerts',[])),'unrelated Guardian or hardware hold')
    alarms = [(a['reason_code'],a['source_path'],a['message']) for gate in (first,last)
              for a in gate['alarms'] if a['severity']!='warning']
    require(alarms==[('UTM_MACRO_MISMATCH','payload',MESSAGE),
        ('MISSING_REQUIRED_INPUT','payload','EQUIPMENT_WORKFLOW_REVIEW_REQUIRED'),
        ('QM_STEP_HELD','payload.equipment_skill_flow_execution','QM_STEP_HELD'),
        ('MISSING_REQUIRED_INPUT','payload.equipment_report.llm_workflow_review.decisions[1]',
         'ValueError: decision could not be validated'),
        ('QM_STEP_HELD','payload.equipment_report.llm_workflow_review.decisions[1].evidence.execution.equipment_handoff',
         'Equipment Skill paused at a verified exception boundary')],'unreviewed alarm')
    return ids


def verify(snapshot,plan,root,memory,rid,audit):
    run = run_directory(root,rid,exact_child=True)
    folder = run/'recovery'
    state = OrchestratorState.model_validate(deepcopy(snapshot['state']))
    idle(state)
    m = state.run_metadata
    spec = state.current_experiment_spec
    trial = spec['qm100t_trial']
    require(state.run_id==rid and state.mode==Mode.LIVE and state.stage==Stage.GUARDIAN and state.is_paused
            and not snapshot['is_running'] and not plan.get('is_planning_busy') and not (folder/'qm_pointer.claim').exists()
            and not any(m.get(k) for k in ('qm_pointer_review','approval_blocked_stage','equipment_explicit_restart',
                'operator_followup_queue','active_safety_sources','utm_clear_execution','equipment_result','orchestrator_pending_handoff'))
            and not spec.get('qm100t_retry') and spec['equipment_agentic_confirm_execute'] is True
            and cr.planned_trial(state,spec,trial)==trial
            and authorization_scope(state)==m['orchestrator_observation_task']['authorization'],
            'not the paused QM entry')
    require(Path(plan['transcript_path']).resolve().parent==cr._transcript_folder(root,rid,snapshot['state'],plan),
            'transcript mismatch')
    original=cr.load_checkpoint(root,rid)['snapshot']['state']['current_experiment_spec']
    require(dict(original,cas_scale=spec['cas_scale'])==spec,'original plan changed')
    confirmation = m['compression_observation']
    approval = read(folder/'compression.claim')
    recapture = read(folder/'compression_observation.claim')
    require(approval['run_id']==rid==recapture['run_id'] and recapture['status']=='claimed'
            and all(m['compression_review'][k]==approval[k] for k in ('confirmed_at','operator','proof','pressure'))
            and all(confirmation[k]==recapture[k] for k in ('requested_at','action','request','run_id'))
            and approval['proof']['trial']==trial and recapture['request']['request_fresh_placement'] is True
            and all(recapture['request'][k]==v for k,v in approval['operator'].items()),
            'missing original compression or placement approval')
    placement = m['utm_verifications']['verification_1']
    require(confirmation['returned'] is True and confirmation['status']=='verified'
            and confirmation['decision']=='equipment_review_required'
            and confirmation['observation_id']==placement['artifact']['observation_id']
            and placement['confirmed'] is True and matches(state,placement['evidence'])
            and cr.placement_context(state,placement['artifact']['session_id'])
            and cr.transfer_mass.require(state,memory)['sha256']==m['compression_review']['proof']['mass'],
            'placement or weighing mismatch')
    ids = failed_gates(state)
    agent = run/f'runtime/loops/loop-{state.loop_count+1:06d}/equipment_agent'
    attempt = agent/'attempt-000001'
    require(list(agent.glob('attempt-*'))==[attempt],'more than one equipment attempt')
    archive = read(attempt/'result.json')
    flow = archive['data']['equipment_skill_flow_execution']
    request,result = command_pair([cr.json.loads(line) for line in (attempt/'events.jsonl').read_text().splitlines()])
    events = no_click(request,result,audit)
    profile = trial['profile_id']
    flowpath = memory/'equipment_runtime/equipment_skill_flow_latest'/(profile+'.json')
    workflow = request['workflow_execution_id']
    inner = request['equipment_skill_execution_id']
    require(archive['status']=='failed' and archive['data']['equipment_workflow_execution_id']==workflow
            and m['equipment_agent_payload']['equipment_workflow_execution_id']==workflow
            and read(flowpath)==flow==m['equipment_agent_payload']['equipment_skill_flow_execution']
            and flow['status']=='blocked' and flow['failure_code']=='QM_STEP_HELD' and flow['run_id']==rid
            and len(flow['transitions'])==1 and flow['transitions'][0]['block_id']==SKILL
            and flow['transitions'][0]['success'] is False and flow['terminal']=='__blocked__'
            and request['runtime_values']==cr.trial_values(trial['parameters'],trial['test_no'])
            and request['equipment_profile_id']==profile and request['runtime_mode']=='live'
            and request['confirm_execute'] is True and request['confirm_live_execute'] is True
            and request['sequence_id']==inner+'-segment-001' and request['experiment_id']==state.experiment_id
            and all(request[k]==v for k,v in scope(state).items()),'different request or plan')
    package = validate_skill_package(memory/'equipment_skills'/SKILL/'0.5.8')
    manifest = package['manifest']
    prog, = package['programs']
    worker = manifest['deployment']['bridge_id']
    require(worker and worker==request['bridge_id'] and manifest['lifecycle']=='deployed'
            and manifest['enabled'] is True and manifest['target_profile']==profile and prog['program_id']==PROGRAM
            and [(e['action'],e.get('target')) for e in prog['sequence'][:3]]==
                [('focus_window',None),('wait_until_image','application'),('click','open_form')]
            and prog['sequence'][0]['title']==TITLE and all(e['required'] is True for e in prog['sequence'][:3])
            and all(e['coordinate_fallback'] is False for e in prog['sequence'][1:3]),'preparation program changed')
    store = EquipmentRuntimeService(memory/'equipment_runtime')
    claim = store.get(snapshot['equipment_runtime']['execution']['execution_id'])
    skill = store.get(inner)
    owner = EquipmentRuntimeService(memory/'equipment_runtime/workflow_decisions').get(workflow)
    for location,expected in ((store.root,{inner,claim['execution_id']}),(store.root/'workflow_decisions',{workflow})):
        related = {f.parent.name for f in (location/'executions').glob('*/state.json')
                   if read(f)['identity']['run_id']==rid}
        require(related==expected,'additional equipment execution')
    exception = skill['metadata']['skill_execution']['exception']
    require(claim==snapshot['equipment_runtime']['execution'] and claim['lifecycle']=='EFFECT_UNKNOWN'
            and claim['identity']['sequence_id']=='qm-cycle-'+SKILL and not claim.get('recovery')
            and claim['command_digest']==canonical_sha256(dict(profile_id=profile,
                command=dict(program_id=SKILL,trial=canonical_sha256(trial))))
            and claim['mode']==skill['mode']=='live' and claim['profile_id']==skill['profile_id']==profile
            and skill['worker']['worker_id']==worker and skill['lifecycle']=='BLOCKED'
            and skill['metadata']['skill_execution']['state']=='EXCEPTION'
            and not skill['metadata']['skill_execution']['completed_segments']
            and skill['metadata']['skill_execution']['attempt']==0
            and exception['segment_id']==PROGRAM and exception['checkpoint_id']=='SEQ_3_CLICK'
            and exception['failure_code']==FAILURE and exception['message']==MESSAGE
            and owner['lifecycle']=='ESCALATED' and owner['workflow_result']['success'] is False
            and owner['metadata']['runtime_mode']=='live' and owner['metadata']['profile_id']==profile
            and owner['identity']['experiment_id']==skill['identity']['experiment_id']==state.experiment_id
            and all(row['identity']['run_id']==rid and row['identity']['specimen_id']==spec['specimen_id']
                    for row in (owner,claim,skill)),'owner, skill or dispatch receipt changed')
    key,_ = cr._identity(state)
    rows = [r for line in (run/'workcell.jsonl').read_text().splitlines()
            if (r:=cr.json.loads(line))['operation'] in ('measure','remove')]
    with cr.Workcell(memory).transaction() as db:
        steps = [tuple(row) for row in db.execute("SELECT id,operation,status,session FROM cell_steps WHERE owner=? AND operation!='transfer'",(key,))]
        held = sorted(row[0] for row in db.execute("SELECT resource FROM cell_owners WHERE owner=?",(key,)))
    require(len(rows)==2 and rows[0]['id']==rows[1]['id'] and [r['status'] for r in rows]==['running','unknown']
            and all(matches(state,r) and r['operation']=='measure' for r in rows)
            and steps==[(rows[0]['id'],'measure','unknown',workflow)]
            and held==m['terminal_review']['resources'] and set(rows[-1]['resources'])<=set(held),'workcell history changed')
    files = [*cr.paths(run,plan),attempt/'events.jsonl',attempt/'result.json',attempt/'manifest.json',
             folder/'compression.claim',folder/'compression_observation.claim',Path(placement['artifact']['path'])]
    return state,dict(**scope(state),workflow=workflow,gates=ids,trial=trial,claim=claim['execution_id'],
        record_hash=canonical_sha256(claim),updated_at=claim['updated_at'],command_digest=claim['command_digest'],
        receipt=dict(skill_execution_id=inner,worker_id=worker,events=events),files=[digest(f) for f in files],
        guardian_review=canonical_sha256(m['guardian_gates'][-2:]),program_hash=canonical_sha256(prog),
        failed_desktop=result['desktop_input'],bridge_url=audit['bridge_url'])


def save(snapshot,plan,root,memory,rid,audit):
    _,proof = verify(snapshot,plan,root,memory,rid,audit)
    body = dict(schema='qm_pointer.v1',snapshot=snapshot,plan=plan,proof=proof,audit=audit)
    claim_recovery(run_directory(root,rid,exact_child=True),'qm_pointer.json',
                   dict(body=body,digest=cr._digest(body)))
    return proof


def load(root,memory,rid):
    file = run_directory(root,rid,exact_child=True)/'recovery/qm_pointer.json'
    require(file.resolve()==file and stat.S_IMODE(file.stat().st_mode)==0o600,'private checkpoint required')
    env = read(file)
    doc = env['body']
    require(doc['schema']=='qm_pointer.v1' and env['digest']==cr._digest(doc),'invalid checkpoint')
    state,proof = verify(doc['snapshot'],doc['plan'],root,memory,rid,doc['audit'])
    require(proof==doc['proof'],'pointer failure evidence changed')
    return state,doc['plan'],proof


async def restore(c,rid):
    inactive(c)
    require(c._state.stage==Stage.IDLE,'idle controller required')
    state,plan,proof = load(c._deps.run_root,c._deps.agent_context.paths.memory_root,rid)
    await cr.robot_idle(state.run_metadata['mtc_execution'])
    inactive(c)
    require(c._state.stage==Stage.IDLE,'controller state changed')
    cr.install_session(c,state,plan)
    return dict(ok=True,status='held',run_id=rid,test_no=proof['trial']['test_no'],
                source_execution_id=proof['workflow'],actuation_performed=False)


def worker_check(bridge,payload,proof):
    health = bridge.health(payload)
    status = input_readiness(health)
    require(status['ok'],status.get('failure_code','QM_WINDOWS_INPUT_NOT_VERIFIED'))
    entries = proof['receipt']['events']
    audit = bridge.request_log(dict(payload,sequence_id=entries[0]['sequence_id']))
    require(health['auth']['authenticated'] is True and health['status']=='ready'
            and audit['ok'] is True and audit['mode']=='live' and audit['tool']=='equipment.pyautogui.request_log'
            and health['bridge_url']==proof['bridge_url']==audit['bridge_url'] and audit['events']==entries,
            'different worker or changed audit')
    return status


def review_gates(state,proof,checked,now):
    require(checked['ok'] is True and checked['status']=='compatible' and failed_gates(state)==proof['gates'],
            'input or Guardian hold')
    for gate in state.run_metadata['guardian_gates'][-2:]:
        gate['audit_log'].update(lifecycle='resolved',resolved_by=proof['attempt_id'],resolved_at=now,
            resolution='operator_reviewed_unclicked_form_opener',resolution_evidence=dict(
                source_execution_id=proof['workflow'],receipt_sha256=canonical_sha256(proof['receipt']),input_status=checked))
    pressure = cr.GuardianAgent._resolve_graph_gate_pressure(state)
    require(pressure['status']!='fail' and not pressure['active_gate_count'] and not pressure['active_incident_count'],
            'remaining Guardian pressure')
    return pressure


async def start(c,rid,req,services):
    """Admit exactly the saved experiment through its usual equipment owner. Never issue a bridge command."""
    from agents.equipment.qm100t_cycle import Cycle
    inactive(c)
    state = c._state
    root = c._deps.run_root
    ctx = c._deps.agent_context
    require(state.run_id==rid and state.stage==Stage.GUARDIAN and state.is_paused and not execution_approval_hold(c),
            'not available for review')
    saved,_,proof = load(root,ctx.paths.memory_root,rid)
    m = saved.run_metadata
    require(state==saved and req.retry_first_click is True and req.source_execution_id==proof['workflow']
            and req.model_dump(exclude={'source_execution_id','retry_first_click'})==m['compression_review']['operator'],
            'explicit same trial retry required')
    cr.check_approval(req,m['compression_review']['proof'])
    require(m['compression_review']['proof']['trial']==proof['trial'] and not c._is_planning_test_spec(state.current_experiment_spec),
            'different trial')
    flow = services._equipment_skill_flow_payload(req.profile_id,requested_run_id=rid)
    cr.check_flow(flow['flow'])
    require(flow['workspace_settings']['execution_mode']=='skill_flow' and flow['readiness']['ready'] is True
            and flow['execution']==m['equipment_agent_payload']['equipment_skill_flow_execution']
            and cr.flow_digest(flow['flow'])==req.flow_digest,'workflow changed')
    worker = proof['receipt']['worker_id']
    bridge = services._equipment_bridge_for_profile(req.profile_id)
    payload = dict(runtime_mode='live',force_live_bridge=True,bridge_id=worker,equipment_profile_id=req.profile_id)
    checked = await asyncio.to_thread(worker_check,bridge,payload,proof)
    await cr.robot_idle(m['mtc_execution'])
    reader = ctx.tools.resource('equipment.qm100t_measurement_reader')(payload)
    measurement = await Cycle(saved,flow['flow'],reader,None,None).read()
    if rejection:=await c._plc_service_start_rejection():
        return rejection
    inactive(c)
    require(c._state is state and state==saved and not execution_approval_hold(c),'state changed')
    now = datetime.now(timezone.utc).isoformat()
    proof['attempt_id'] = uuid4().hex
    pressure = review_gates(saved,proof,checked,now)
    admission = dict(run_id=rid,confirmed_at=now,operator=req.model_dump(),pressure=pressure,
                     proof=proof,windows_input=checked,measurement=measurement)
    m['equipment_explicit_restart'] = dict(**scope(saved),kind='qm_pointer_rejection',requested_by='operator',
        source_execution_id=proof['workflow'],attempt_id=proof['attempt_id'])
    m['qm_pointer_review'] = dict(status='claimed',**admission)
    claim_recovery(run_directory(root,rid,exact_child=True),'qm_pointer.claim',admission)
    state.run_metadata = m
    review = state.run_metadata['qm_pointer_review']

    async def continuation():
        try:
            idle(state)
            require(c._state is state and state.is_paused and state.stage==Stage.GUARDIAN
                    and not c._active_safety_sources() and not _guardian_resume_hold(c)
                    and state.current_experiment_spec==saved.current_experiment_spec,'review changed')
            spec = deepcopy(state.current_experiment_spec)
            review['status']='submitted'
            state.is_paused=False
            with qm_pointer.admitted(state,proof):
                result = await c._run_planning_loop_tail(spec,cycle_index=state.loop_count+1,
                        total_cycles=c._planning_cycle_limit(spec),resume_stage=Stage.EQUIPMENT,
                        pause_after_equipment=True)
            review['decision'] = result['decision']
        except Exception as exc:
            review['error']=f'{type(exc).__name__}: {exc}'
        finally:
            if c._state is state:
                state.is_paused=True
                review['status']='returned'
                await c._emit_control_event('qm_pointer.returned','Equipment step returned. No removal dispatched.',
                      dict(run_id=rid,decision=review.get('decision'),error=review.get('error')))
    c._set_planning_handoff_task(asyncio.create_task(continuation()))
    return dict(ok=True,run_id=rid,test_no=req.test_no,status='admitted',pause_after_equipment=True)
