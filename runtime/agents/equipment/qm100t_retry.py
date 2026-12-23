"""Bind an explicit QM retry to its original scope and pinned worker receipt."""
from pydantic import BaseModel, ConfigDict

from agents.equipment.qm100t_cycle import PROFILE, ORDER, trial_values
from utils.equipment_runtime_service import QM_PREPARATION_PROGRAMS
from utils.equipment_skill_runtime import canonical_sha256, validate_skill_package


class RetryRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    execution_id: str
    skill_execution_id: str
    expected_updated_at: str


def prepare_retry(store, registry, bridge, retry, parameters, digest, *, profile_id=PROFILE):
    """Read evidence only; the dispatch store consumes the retry atomically later."""
    claim = store.get(retry.execution_id)
    inner = store.get(retry.skill_execution_id)
    version = inner['execution_ref'].get('version')
    identity = claim['identity']
    exception = inner.get('metadata', {}).get('skill_execution', {}).get('exception', {})
    form_open = (exception.get('checkpoint_id') == 'SEQ_3_WAIT_UNTIL_IMAGE'
                 and exception.get('failure_code') == 'UI_LOCATOR_NOT_FOUND')
    prior = claim.get('recovery') or {}
    prior_ok = (prior.get('kind') == 'operator_retry_after_verified_no_action'
                and not claim.get('recovery_history')) if form_open else not prior
    if (claim['lifecycle'] != 'EFFECT_UNKNOWN' or not prior_ok
            or claim['updated_at'] != retry.expected_updated_at
            or claim['profile_id'] != profile_id or claim['mode'] != 'live'
            or claim['execution_ref'] != {'type':'program', 'program_id':ORDER[0]}
            or inner['profile_id'] != profile_id or inner['mode'] != 'live'
            or version not in QM_PREPARATION_PROGRAMS
            or inner['execution_ref'] != {'type':'skill', 'skill_id':ORDER[0], 'version':version}
            or any(inner['identity'][k] != identity[k] for k in ('run_id','specimen_id'))):
        raise ValueError('The rejected QM attempt changed or belongs to another scope')
    test_no = inner['identity']['experiment_id']
    trial_values(parameters, test_no)
    trial = {'parameters':parameters, 'test_no':test_no, 'source':'operator_entered',
             'confirmed':True, 'flow_digest':digest}
    command_digest = canonical_sha256({'profile_id':profile_id,
        'command':{'program_id':ORDER[0], 'trial':canonical_sha256(trial)}})
    if command_digest != claim.get('command_digest'):
        raise ValueError('Retry parameters or reviewed flow differ from the original trial')
    package = validate_skill_package(registry.root / ORDER[0] / version)
    manifest = package['manifest']
    segment = QM_PREPARATION_PROGRAMS[version]
    if (manifest.get('skill_id') != ORDER[0] or manifest.get('version') != version
            or exception.get('segment_id') != segment or not package['programs']
            or package['programs'][0].get('program_id') != segment):
        raise ValueError('The registered preparation revision changed')
    if form_open:
        prefix = package['programs'][0].get('sequence', [])[:3]
        if (len(prefix) != 3 or [(a.get('action'), a.get('target')) for a in prefix] != [
                ('wait_until_image', 'application'), ('click', 'open_form'), ('wait_until_image', 'form')]
                or any(a.get('coordinate_fallback') is not False or a.get('required') is not True
                       or not a.get('image_candidates') for a in prefix)
                or inner['created_at'] <= prior.get('at', '')):
            raise ValueError('The reviewed preparation prefix no longer proves a form-only failure')
    worker = manifest.get('deployment', {}).get('bridge_id')
    if (manifest.get('lifecycle') != 'deployed' or manifest.get('enabled') is not True
            or manifest.get('target_profile') != profile_id or not worker
            or worker != inner['worker'].get('worker_id')):
        raise ValueError('The registered worker binding changed')
    sequence = inner['execution_id'] + '-segment-001'
    connection = {'runtime_mode':'live','force_live_bridge':True,'bridge_id':worker,'sequence_id':sequence}
    expected_url = bridge._bridge_url(connection)
    audit = bridge.request_log(connection)
    events = [e for e in audit.get('events', []) if e.get('sequence_id') == sequence]
    if (audit.get('ok') is not True or not expected_url or audit.get('bridge_url') != expected_url
            or bridge._bridge_url(connection) != expected_url or len(events) != 2
            or any(e.get('program_id') != segment for e in events)):
        raise ValueError('The pinned worker has no unambiguous rejection receipt')
    return {'execution_id':claim['execution_id'], 'expected_updated_at':claim['updated_at'],
        'command_digest':command_digest, 'run_id':identity['run_id'], 'skill_version':version,
        'specimen_id':identity['specimen_id'], 'experiment_id':test_no,
        **({'recovery_kind':'form_open'} if form_open else {}),
        'receipt':{'skill_execution_id':inner['execution_id'], 'worker_id':worker, 'events':events}}
