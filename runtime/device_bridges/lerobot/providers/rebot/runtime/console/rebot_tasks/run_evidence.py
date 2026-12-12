"""Optional provenance for the normal task run. No changes to saved tasks or motion XML."""
from datetime import datetime
import math


def research_context(data):
    if data is None:
        return None
    required = {'run_id', 'experiment_id', 'loop_id', 'specimen_id', 'target'}
    if (not isinstance(data, dict) or not required <= data.keys() or
            data.keys() - required - {'print_job_id'} or data['target'] not in ('physical', 'isaac') or
            any(not isinstance(v, str) or not v.strip() or len(v) > 160 for v in data.values())):
        raise ValueError('Invalid research run identity')
    return dict(data)


def measurements(run, job):
    """Copy a received sample only from this revision, active node and execution window."""
    if (not job or job.get('operation') != 'run' or job.get('source') != 'held'
            or job.get('project_id') != run['task_id'] or job.get('revision') != run['revision']
            or job.get('run_id', run['id']) != run['id'] or not job.get('job_id')
            or job.get('node_id') not in run['node_states']
            or job.get('measurement_state') not in ('measured', 'unavailable')):
        return
    stamp = job.get('measurement_at')
    if type(stamp) not in (float, int) or not math.isfinite(stamp):
        return
    if stamp < datetime.fromisoformat(run['started_at']).timestamp():
        return
    weight = job.get('weight_g')
    measured = job['measurement_state'] == 'measured'
    if measured and (type(weight) not in (float, int) or not math.isfinite(weight)):
        return
    record = {k: job.get(k) for k in ('job_id', 'node_id', 'assigned_side', 'scale_profile_id',
              'scale_session_id', 'scale_revision', 'measurement_at', 'measurement_state',
              'measurement_error', 'weight_sequences', 'weight_samples')}
    record.update(weight_g=weight if measured else None, unit='g', source='mtc_transfer')
    run.setdefault('measurements', {})[job['job_id']] = record
