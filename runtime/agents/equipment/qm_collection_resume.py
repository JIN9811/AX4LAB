"""One-use, collection-only re-entry into the existing QM equipment workflow."""
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from utils.equipment_skill_runtime import canonical_sha256,validate_skill_package
from utils.utm_clear_cycle import matches
from .qm100t_cycle import ORDER

_permission=ContextVar('collection_only',default=None)


def verify_tail(memory,worker,profile):
    out={}
    for key in ORDER[11:]:
        package=validate_skill_package(memory/'equipment_skills'/key/'0.5.0')
        manifest=package['manifest']
        prog,=package['programs']
        seq=prog['sequence']
        if (manifest['deployment']['bridge_id']!=worker or manifest['target_profile']!=profile
                or not manifest['enabled'] or manifest['lifecycle']!='deployed'
                or prog['program_id']!=key+'_0_5_0_segment_001'
                or [(a['action'],a.get('target'),a.get('expected_text')) for a in seq]!=[
                    ('assert_exact_field','identity_test_no','{test_no}'),
                    ('assert_exact_field','identity_sample_no','{sample_no}'),('screenshot',None,None)]
                or not all(a.get('required') is True for a in seq)):
            raise ValueError('Only exact read-only QM result checks are permitted')
        out[key]=canonical_sha256(prog)
    return out


@contextmanager
def admitted(state,proof):
    token=_permission.set((state,proof))
    try:
        yield
    finally:
        _permission.reset(token)


def current(state):
    entry=_permission.get()
    if not entry:
        return None
    owner,proof=entry
    req=owner.run_metadata.get('equipment_explicit_restart',{})
    if (owner is not state or not matches(owner,proof) or not matches(owner,req)
            or req.get('kind')!='qm_collection_only' or req.get('requested_by')!='operator'
            or req.get('source_execution_id')!=proof['workflow'] or req.get('attempt_id')!=proof['attempt_id']
            or owner.current_experiment_spec.get('qm100t_trial')!=proof['trial']
            or owner.is_paused or owner.stop_requested or owner.safe_stop_requested or owner.emergency_stop_requested):
        raise ValueError('Collection review no longer current')
    return proof


def resume_checkpoint(state,execution_id):
    proof=current(state)
    if not proof:
        return None
    cp=deepcopy(proof['checkpoint'])
    if cp['next_index']!=11 or cp['workflow_execution_id']!=proof['workflow']:
        raise ValueError('Only the final file and screen checks may resume')
    cp['workflow_execution_id']=execution_id
    cp.pop('flow_execution_id',None)
    return cp


def restrict_tool(state,tool,payload):
    if _permission.get() is None:
        return
    proof=current(state)
    if tool in ('equipment.pyautogui.screenshot','equipment.pyautogui.request_log',
                'equipment.pyautogui.health','equipment.pyautogui.list_programs'):
        return
    if tool=='equipment.pyautogui.collect_qm_raw_csv' and payload==proof['payload']:
        return
    if (tool=='equipment.pyautogui.run' and payload.get('bridge_id')==proof['worker']
            and payload.get('program_id') in {key+'_0_5_0_segment_001' for key in ORDER[11:]}
            and payload.get('run_id')==proof['run_id'] and payload.get('specimen_id')==proof['specimen_id']
            and not payload.get('sequence') and not payload.get('raw_data_source')):
        return
    raise ValueError('Outside the read-only QM collection scope')


def attach(cycle,checkpoint,memory,worker):
    proof=current(cycle.state)
    if not proof:
        return
    if (not checkpoint or checkpoint['next_index']!=11 or worker!=proof['worker']
            or checkpoint['transitions']!=proof['checkpoint']['transitions']
            or verify_tail(memory,worker,cycle.profile_id)!=proof['programs']):
        raise ValueError('QM collection boundary changed')
    cycle.started=proof['started']
    cycle.approach=proof['approach']
    cycle.returned_position=proof['returned_position']
    cycle.completed=list(ORDER[:11])


def claim_sequence(cycle,request):
    proof=current(cycle.state)
    key=request['skill_id']
    sequence='qm-cycle-'+key
    if not proof:
        return sequence
    if (key not in ORDER[11:] or request['version']!='0.5.0' or request['_qm_worker']!=proof['worker']
            or cycle.completed!=list(ORDER[:ORDER.index(key)])):
        raise ValueError('Only the pending read-only QM checks are permitted')
    if key==ORDER[11]:
        original=cycle.store.get(proof['claim'])
        if original['lifecycle']!='EFFECT_UNKNOWN' or original['identity']['sequence_id']!=sequence:
            raise ValueError('Original collection receipt changed')
        # Preserve the denied dispatch and the one new file request as distinct records.
        return sequence+'-after-denial-'+proof['call_id']
    return sequence


def confirm_contact(path,expected_size):
    """Use the original QM trace for sustained contact before the existing 10 mm travel limit."""
    from pathlib import Path
    from utils.utm_csv import parse_utm_csv_bytes
    raw=Path(path).read_bytes()
    rows,probe=parse_utm_csv_bytes(raw)
    if len(raw)!=expected_size or not probe['ok'] or probe['source_format']!='qmesys_raw':
        raise ValueError('Original QM trace not verified')
    first=last=None
    count=0
    for row in rows:
        if row['displacement_mm']>=10:
            break
        t=row['time_s']
        if row['force_N']<=.1*9.80665:
            first=last=None
            count=0
            continue
        if last is not None and t<=last:
            continue
        if first is None:
            first=t
        last=t
        count+=1
        if count>=3 and t-first>=.3:
            return True
    raise ValueError('No sustained contact confirmed by original QM trace')


def check_trace(cycle):
    proof=current(cycle.state)
    if proof:
        cycle.contact_confirmed=confirm_contact(cycle.csv['result_file'],proof['found']['file']['size_bytes'])
