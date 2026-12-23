"""Ephemeral authority for an individually verified, unclicked QM form opener."""
from contextlib import contextmanager
from contextvars import ContextVar
from utils.equipment_skill_runtime import canonical_sha256

_permission = ContextVar('qm_form_opener',default=None)


@contextmanager
def admitted(state,proof):
    token = _permission.set((state,proof))
    try:
        yield
    finally:
        _permission.reset(token)


def current(state):
    permission = _permission.get()
    if not permission or permission[0] is not state:
        return None
    proof = permission[1]
    restart = state.run_metadata.get('equipment_explicit_restart') or {}
    spec = state.current_experiment_spec
    if (state.run_id!=proof['run_id'] or state.loop_count!=proof['loop_id']
            or spec['specimen_id']!=proof['specimen_id'] or spec['qm100t_trial']!=proof['trial']
            or restart.get('source_execution_id')!=proof['workflow']
            or restart.get('attempt_id')!=proof['attempt_id'] or restart.get('requested_by')!='operator'
            or state.is_paused or state.stop_requested or state.emergency_stop_requested or state.safe_stop_requested):
        raise ValueError('QM recovery scope changed')
    return proof


def permits(record,receipt):
    permission = _permission.get()
    proof = current(permission[0]) if permission else None
    return bool(proof and proof['receipt']==receipt and record['execution_id']==proof['claim']
                and record['updated_at']==proof['updated_at'] and record['command_digest']==proof['command_digest']
                and canonical_sha256(record)==proof['record_hash'])


def reclaim(cycle,request,record):
    proof = current(cycle.state)
    if not (proof and request.get('_qm_worker')==proof['receipt']['worker_id']
            and request['version']=='0.5.8' and proof['claim']==record['execution_id']
            and record['lifecycle']=='EFFECT_UNKNOWN' and cycle.scope==canonical_sha256(proof['trial'])):
        raise ValueError('Different QM command or worker')
    return cycle.store.reclaim_pointer_rejection(record['execution_id'],expected_updated_at=proof['updated_at'],
           command_digest=proof['command_digest'],receipt=proof['receipt'])
