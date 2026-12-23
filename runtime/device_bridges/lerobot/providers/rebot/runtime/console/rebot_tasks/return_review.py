"""An inspected empty exterior return is distinct from a failure before motion."""
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import re
import stat

from .scene_review import eligible
from .store import Conflict


def _trace(lines, arm, detail, start, end):
    events = [json.loads(row) for row in lines.splitlines()]
    names = [e['event'] for e in events]
    prefix = ['START','PICK_PLANNER_PRELOAD_START','PICK_PLANNER_PRELOAD','TABLE_REGISTRATION',
              'CAPTURE_READY','SPECIMEN_COLLISION','MTC_PRINTER_IK_SCREENED','MTC_PLACEMENT_GEOMETRY_SCREENED']
    rejected = ['MTC_NATIVE_PLAN_TIMING','MTC_NATIVE_PLAN_TIMING','MTC_WEIGH_GOALS_RANKED',
                'MTC_GRASP_PLACEMENT_REJECTED']
    suffix = ['MTC_PRINTER_ARM_REJECTED','PICK_EXECUTION','ERROR','FINISH']
    n = names.count('MTC_GRASP_PLACEMENT_REJECTED')
    if not n or names != prefix + rejected*n + suffix:
        return False
    reject, home, error, finish = events[-4:]
    times = [start, *(e['timestamp'] for e in events), end]
    return (times == sorted(times) and events[0]['operation'] == 'mtc_transfer_run'
            and events[0]['region']['surface'] == reject['printer'] == 'printer_' + arm
            and reject['side'] == arm and reject['reason'].startswith('MTC planning failed:')
            and detail == error['message'] == finish['detail'] == f"Printer pickup unavailable: {arm}: " + reject['reason']
            and any('UTM' in e['reason'] for e in events if e['event'] == rejected[-1])
            and finish['phase'] == 'FAILED' and (home['status'],home['code'],home['moveit_code']) == (4,1,1))


def _receipt(run, first):
    if not (first and eligible(first) and run['status']=='FAILED' and run['plan_only'] is False
            and run['pause_revision']==0 and run['pause_state']=='RUNNING'
            and all(run[k]==first[k] for k in ('task_id','revision','mode','snapshot','xml_sha256','research'))
            and not any(k in run for k in ('measurements','measurement_error','attachment','resolved_at',
                                           'utm_placement','pickup_execution','empty_return_review'))
            and re.fullmatch('[0-9a-f]{32}',run['retry_approval'])):
        return False
    return observation_receipt(run,first['finished_at'])


def observation_receipt(run, earliest):
    """Bind the complete native observation and subsequent pickup rejection."""
    root = run['snapshot']['root']
    view, pickup, _ = root['children']
    arm = pickup['params']['arm']
    rid, vid, pid = root['id'],view['id'],pickup['id']
    reason = run['error']
    if not reason.startswith(pid + ': MTC transfer FAILED: Printer pickup unavailable: ' + arm + ': '):
        return False
    expected = [('', 'RUNNING', 'Planning and native MTC execution'),
                (rid,'RUNNING',''), (vid,'RUNNING',''), (vid,'SUCCESS',f'MTC executed 4 stages for {arm}_arm'),
                (vid,'SUCCESS',''), (pid,'RUNNING',''), (pid,'FAILURE',reason[len(pid)+2:]),
                (pid,'FAILURE',''), (vid,'IDLE',''), (pid,'IDLE',''), (rid,'FAILURE',''),
                (rid,'IDLE',''), ('','FAILURE',reason)]
    rows = run['events']
    times = [datetime.fromisoformat(t) for t in
             [earliest,run['started_at'],*(e['time'] for e in rows),run['finished_at']]]
    return (times == sorted(times) and run['message'] == reason
            and run['node_states']=={rid:'FAILURE',vid:'SUCCESS',pid:'FAILURE'}
            and [e['seq'] for e in rows]==list(range(1,len(expected)+1))
            and [(e['node_id'],e['status'],e['message']) for e in rows]==expected)


def evidence(path, runs, run):
    """Authenticate both archives and the operator review. Never infer a return from a status."""
    try:
        if not run or not _receipt(run, runs.get(run.get('retry_of'))):
            return None
        ident = run['id']
        if not re.fullmatch('[0-9a-f]{32}',ident):
            return None
        record = path/'reviews'/(ident+'.json')
        if record.is_symlink() or stat.S_IMODE(record.stat().st_mode)!=0o600:
            return None
        encoded = record.read_bytes()
        review = json.loads(encoded)
        if not (review['verified'] is True and review['empty_platen_confirmed'] is True
                and review['empty_return_confirmed'] is True and review['observation']=='utm_platen_other_returns'
                and review['source']==ident and review['run_id']==run['research']['run_id']
                and review['boxes']>0 and re.fullmatch(r'\d{8}-\d{6}-[a-f0-9]{6}',review['worker'])):
            return None
        saved = (path/'runs'/(ident+'.json')).read_bytes()
        root = Path('/workspace/.runtime/grasp-search') if path == Path('/data') else path.parent/'grasp-search'
        trace = (root/review['worker']/'events.jsonl').read_bytes()
        arm = run['snapshot']['root']['children'][1]['params']['arm']
        detail = run['error'].split(': MTC transfer FAILED: ',1)[1]
        start, end = [datetime.fromisoformat(run['events'][i]['time']).timestamp() for i in (5,6)]
        if (json.loads(saved)==run and sha256(saved).hexdigest()==review['receipt_sha256']
                and sha256(trace).hexdigest()==review['trace_sha256']
                and datetime.fromisoformat(run['finished_at']).timestamp()<review['verified_at']
                and _trace(trace, arm, detail, start, end)):
            return sha256(encoded).hexdigest()
    except (OSError,KeyError,ValueError,TypeError,IndexError,AttributeError,OverflowError):
        pass
    return None


def review_return(path, runs, grant, context, task_id, revision, mode):
    if (set(grant) != {'source','approval','operator_confirmed','empty_return_review'}
            or not isinstance(grant['source'],str) or grant['operator_confirmed'] is not True
            or not isinstance(grant['approval'],str) or not re.fullmatch('[0-9a-f]{32}',grant['approval'])):
        raise Conflict('Incomplete exterior return review.')
    src = runs.get(grant['source'])
    proof = evidence(path,runs,src)
    if (not proof or proof != grant['empty_return_review'] or not context or src['research'] != context
            or src['task_id'] != task_id or type(revision) is not int or src['revision'] != revision
            or mode!='planning' or src['retry_approval']==grant['approval']):
        raise Conflict('Exterior return has no matching observation review.')
    matches = [r for r in runs.values() if r.get('research')==context and r['task_id']==task_id]
    for r in matches:
        if (r.get('retry_of')==src['id'] and r.get('retry_approval')==grant['approval']
                and r.get('empty_return_review')==proof):
            return src,r
    if len(matches)!=2 or any(r is not src and r['started_at']>=src['started_at'] for r in runs.values()):
        raise Conflict('Intervening execution after empty return.')
    return src,None
