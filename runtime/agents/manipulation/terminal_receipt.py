"""Identify a delayed native terminal reply without issuing a second command."""
from datetime import datetime
from experiments.transfer_mass import WEIGH

LOST = 'Runtime connection lost before a terminal action result.'


def uncertain(r):
    return (r.get('ok') is True and r.get('status') == 'UNKNOWN' and r.get('error') == LOST
            and r.get('plan_only') is False and r.get('execution_target') == 'physical'
            and r.get('mode') == 'planning' and r.get('task_id') in WEIGH
            and r.get('id') and r.get('id') == r.get('robot_run_id') and not r.get('finished_at'))


def matches(previous, final):
    try:
        if not (uncertain(previous) and final['ok'] is True and final['status'] == 'SUCCEEDED'
                and final['plan_only'] is False and not final.get('error') and not final.get('measurement_error')
                and datetime.fromisoformat(final['finished_at']) >= datetime.fromisoformat(final['started_at'])
                and all(previous[k] == final[k] for k in ('id','robot_run_id','task_id','revision','xml_sha256',
                       'mode','research','execution_target','started_at','schema'))
                and all(previous.get(k)==final.get(k) for k in ('retry_of','retry_approval'))
                and final['utm_placement']['robot_run_id']==final['pickup_execution']['robot_run_id']==final['id']
                and final['utm_placement']['source']=='mtc_terminal_utm_transfer'
                and final['pickup_execution']['source']=='saved_mtc'
                and final['node_states'] and all(v=='SUCCESS' for v in final['node_states'].values())
                and (not previous.get('measurements') or previous['measurements']==final['measurements'])):
            return False
        sample, = final['measurements'].values()
        return (sample['measurement_state']=='measured' and sample['node_id']==final['utm_placement']['node_id']
                and sample['job_id'] in final['measurements'])
    except (KeyError,IndexError,AttributeError,TypeError,ValueError):
        return False


def frames(state, final, status, history):
    """Reconcile the live serial owner's original frames with the terminal task."""
    scale = state.current_experiment_spec['cas_scale']
    sample, = final['measurements'].values()
    if not (scale['session_id']==status['session_id']==history['session_id']
            and status['profile_id']==scale['profile_id']
            and status['active_revision']==status['saved_revision']==scale['revision']
            and status['state']=='connected' and not status['needs_reconnect'] and not status['polling']
            and history['gap'] is False and all(scale[k]==sample['scale_'+k] for k in scale)):
        raise ValueError('Physical scale session changed')
    tare = state.run_metadata['transfer_tare']
    seq = [r['sequence'] for r in tare]+sample['weight_sequences']
    rows = [r for r in history['events'] if r['kind']=='measurement' and seq[0]<=r['sequence']<=seq[-1]]
    if not (len(rows)==6 and [r['sequence'] for r in rows]==seq and rows[:3]==tare
            and all(r['valid'] is True and r.get('stable') is not False and r['units']['weight']=='g' for r in rows)
            and all(r['sequence']==x['sequence'] and r['received_at']==x['received_at']
                    and r['values']['weight']==x['grams'] and r.get('stable')==x.get('stable')
                    for r,x in zip(rows[3:],sample['weight_samples'],strict=True))):
        raise ValueError('CAS frames do not match task')
    return rows


from contextlib import contextmanager
from contextvars import ContextVar

_review = ContextVar('terminal_status_only',default=None)


@contextmanager
def admitted(state, item):
    token = _review.set((state, item))
    try:
        yield
    finally:
        _review.reset(token)


def active(state):
    from .startup_retry import _scope
    bound = _review.get()
    if not bound:
        return None
    owner, item = bound
    if (owner is not state or state.run_metadata.get('terminal_review') is not item
            or item['scope'] != _scope(state) or state.current_experiment_spec.get('equipment_agentic_confirm_execute') is not False
            or state.run_metadata['printer_wait_recovery']['pause_before_equipment'] is not True):
        raise ValueError('Terminal review scope changed')
    return item
