"""Reconcile the very first native observation before any plan or dispatch."""
from datetime import datetime
from hashlib import sha256
import re

from .model import to_xml
from .store import Conflict

TIMEOUT = 'Planning scene request timed out'


def eligible(run):
    """Fail closed on another tree, partial trace, new outcome or uncertain command."""
    try:
        task = run['snapshot']
        root = task['root']
        view, pickup, transfer = root['children']
        v = view['params']
        arm = pickup['params']['arm']
        research = run['research']
        if not (run['status'] == 'FAILED' and run['mode'] == 'planning' and run['plan_only'] is False
                and research['target'] == 'physical' and research['print_job_id']
                and task['id'] == run['task_id'] and type(run['revision']) is int
                and run['pause_revision'] == 0 and run['pause_state'] == 'RUNNING'
                and not any(k in run for k in ('retry_of','measurements','measurement_error','attachment','resolved_at'))
                and root['type'] == 'Sequence' and view['type'] == 'MtcTask'
                and not view['children'] and v['operation'] == 'run' and arm in ('left','right')
                and v['mtc_task']['group'] == arm + '_arm' and not v.get('vision_backend')
                and pickup['type'] == transfer['type'] == 'MtcTransfer'
                and pickup['params']['source'] in ('printer_left', 'printer_right')
                and pickup['params']['destination'] == 'held_home'
                and transfer['params']['source'] == 'held' and transfer['params']['destination'] == 'utm_platen'
                and transfer['params']['arm'] == arm):
            return False
        rid, vid = root['id'], view['id']
        reason = vid + ': ' + TIMEOUT
        expected = [('', 'RUNNING', 'Planning and native MTC execution'),
                    (rid, 'RUNNING', ''), (vid, 'RUNNING', ''), (vid, 'FAILURE', TIMEOUT),
                    (vid, 'FAILURE', ''), (vid, 'IDLE', ''), (rid, 'FAILURE', ''),
                    (rid, 'IDLE', ''), ('', 'FAILURE', reason)]
        rows = run['events']
        times = [datetime.fromisoformat(value) for value in
                 [run['started_at'], *(e['time'] for e in rows), run['finished_at']]]
        return (run['error'] == run['message'] == reason
                and run['node_states'] == {rid:'FAILURE', vid:'FAILURE'}
                and times == sorted(times) and [e['seq'] for e in rows] == list(range(1,len(expected)+1))
                and [(e['node_id'], e['status'], e['message']) for e in rows] == expected
                and sha256(to_xml(task, execution_revision=run['revision']).encode()).hexdigest() == run['xml_sha256'])
    except (KeyError, TypeError, AttributeError, ValueError, IndexError):
        return False


def review(runs, grant, context, task_id, revision, mode):
    if not (isinstance(grant, dict) and set(grant) == {'source','approval','operator_confirmed'}
            and grant['operator_confirmed'] is True and isinstance(grant['approval'],str)
            and re.fullmatch('[0-9a-f]{32}', grant['approval']) and isinstance(grant['source'], str)):
        raise Conflict('A reviewed observation failure is required.')
    source = runs.get(grant['source'])
    if not (context and source and eligible(source) and source['research'] == context
            and source['task_id'] == task_id and type(revision) is int and source['revision'] == revision
            and mode == 'planning'):
        raise Conflict('Observation failure does not match this execution.')
    matches = [r for r in runs.values() if r.get('research') == context and r['task_id'] == task_id]
    for r in matches:
        if r.get('retry_of') == source['id'] and r.get('retry_approval') == grant['approval']:
            return source, r
    if len(matches) != 1 or any(r is not source and r['started_at'] >= source['started_at'] for r in runs.values()):
        raise Conflict('Another execution intervened. Reconcile before continuing.')
    return source, None
