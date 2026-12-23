"""Recognise an empty return before a UTM grasp, using both owners' original records."""
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import re

from .store import Conflict

# These exceptions precede the grasp plan. A new message or an extra action in
# either trace must be reviewed independently, never inferred from "FAILED".
_RIM = {'No dominant tabletop within registration limits',
        'Insufficient table coverage or unreliable plane'}
_BODY = {'Multiple bodies have GraspNet contacts', 'No unambiguous GraspNet contact on the platen specimen'}
_PREFIX = ['START', 'PICK_PLANNER_PRELOAD_START', 'PICK_PLANNER_PRELOAD']
_SUFFIX = ['MTC_PRINTER_ARM_REJECTED', 'PICK_EXECUTION', 'ERROR', 'FINISH']


def _timestamp(row):
    stamp = datetime.fromisoformat(row)
    if stamp.tzinfo is None:
        raise ValueError('missing timezone')
    return stamp.timestamp()


def _trace(rows, arm, reason, start, end):
    expected = _PREFIX + (['DETECTION','FUSION'] if reason in _BODY else []) + _SUFFIX
    if reason not in (_BODY | _RIM) or [e['event'] for e in rows] != expected:
        return False
    rejected, home, error, finish = rows[-4:]
    times = [start, *(r['timestamp'] for r in rows), end]
    return (all(a <= b for a,b in zip(times,times[1:]))
            and rows[0]['operation'] == 'mtc_transfer_run'
            and rows[0]['region']['surface'] == rejected['printer'] == 'utm_platen'
            and rejected['side'] == arm and rejected['reason'] == reason
            and all(type(home[k]) is int for k in ('status','code','moveit_code'))
            and (home['status'],home['code'],home['moveit_code']) == (4,1,1)
            and finish['phase'] == 'FAILED'
            and finish['detail'] == error['message'] == f'UTM platen pickup unavailable: {arm}: {reason}')


def _workers(root, run, arm, node_id, start, end, reason):
    # Use request.identity and the actual sensor record. Older manifests can
    # carry the GUI's selected arm in the outer display fields during fallback.
    for folder in root.iterdir():
        if (folder.is_symlink() or not re.fullmatch(r'\d{8}-\d{6}-[a-f0-9]{6}',folder.name)
                or not (folder/'manifest.json').is_file()):
            continue
        raw = (folder/'manifest.json').read_bytes()
        manifest = json.loads(raw)
        req = manifest.get('mtc_transfer') or {}
        if (req.get('project_id') != run['task_id'] or req.get('revision') != run['revision']
                or req.get('node_id') != node_id or req.get('side') != arm):
            continue
        lines = (folder/'events.jsonl').read_bytes()
        records = [json.loads(line) for line in lines.splitlines()]
        if not records or not start <= records[0]['timestamp'] <= end:
            continue
        camera = (folder/('platen-specimen-'+arm)/'metadata.json').read_bytes()
        info = json.loads(camera)
        if (req['source'] != 'utm_platen' or req['destination'] != 'held_home' or req['operation'] != 'run'
                or manifest['grasp_backend'] != 'graspnet' or manifest['region'] != records[0]['region']
                or info['side'] != arm or info['hardware_fault'] or not info['serial']
                or not start <= info['time'] <= end or not _trace(records,arm,reason,start,end)):
            raise ValueError('unverified return')
        yield [folder.name, *(sha256(v).hexdigest() for v in (raw,lines,camera))]


def _returns(path, run):
    root = run['snapshot']['root']
    choice, release = root['children']
    if (root['type'],choice['type'],release['type']) != ('Sequence','Fallback','Fallback'):
        raise ValueError('unexpected removal tree')
    rid, cid = root['id'], choice['id']
    rows = run['events']
    expected = [('', 'RUNNING','Planning and native MTC execution'),(rid,'RUNNING',''),(cid,'RUNNING','')]
    states = {rid:'FAILURE', cid:'FAILURE'}
    idle = []
    tree = Path('/workspace/.runtime/grasp-search') if path == Path('/data') else path.parent/'grasp-search'
    for arm, seq in zip(('left','right'),choice['children'],strict=True):
        view, pick = seq['children']
        sid, vid, pid = seq['id'],view['id'],pick['id']
        p = pick['params']
        if ((seq['type'], view['type'], pick['type']) != ('Sequence','MtcTask','MtcTransfer')
                or view['params']['operation'] != 'run' or view['params']['mtc_task']['group'] != arm+'_arm'
                or p['arm'] != arm or p['source'] != 'utm_platen' or p['destination'] != 'held_home'
                or p['operation'] != 'run' or p['vision_backend'] != 'graspnet'):
            raise ValueError('unexpected removal nodes')
        expected.extend([(sid,'RUNNING',''),(vid,'RUNNING',''),(vid,'SUCCESS',f'MTC executed 4 stages for {arm}_arm'),
                         (vid,'SUCCESS',''),(pid,'RUNNING','')])
        begin, end = rows[len(expected)-1:len(expected)+1]
        failure = end['message']
        prefix = f'MTC transfer FAILED: UTM platen pickup unavailable: {arm}: '
        if not failure.startswith(prefix):
            raise ValueError('not a return')
        trace, = _workers(tree,run,arm,pid,_timestamp(begin['time']),_timestamp(end['time']),failure[len(prefix):])
        yield trace
        states.update({sid:'FAILURE',vid:'SUCCESS',pid:'FAILURE'})
        expected.extend([(pid,'FAILURE',failure),(pid,'FAILURE',''),(vid,'IDLE',''),(pid,'IDLE',''),(sid,'FAILURE','')])
        idle.append((sid,'IDLE',''))
    detail = pid+': '+failure
    expected += idle + [(cid,'FAILURE',''),(cid,'IDLE',''),(rid,'FAILURE',''),(rid,'IDLE',''),('','FAILURE',detail)]
    times = [_timestamp(run['started_at']), *(_timestamp(e['time']) for e in rows), _timestamp(run['finished_at'])]
    if (not run['error'] == run['message'] == detail or states != run['node_states'] or times != sorted(times)
            or [(e['seq'],e['node_id'],e['status'],e['message']) for e in rows]
            != [(i,*e) for i,e in enumerate(expected,1)]):
        raise ValueError('changed terminal receipt')


def evidence(path, run):
    try:
        if (run.get('status') != 'FAILED' or run['mode'] != 'planning' or run['plan_only'] is not False
                or run['pause_revision'] != 0 or run['pause_state'] != 'RUNNING'
                or run['research']['target'] != 'physical' or run['snapshot']['id'] != run['task_id']
                or not re.fullmatch('[a-f0-9]{32}',run['id'])
                or any(k in run for k in ('attachment','measurements','pickup_execution','resolved_at',
                                           'retry_of','retry_approval','utm_placement','utm_removal','measurement_error'))
                or 'UTM platen pickup unavailable:' not in run['error']):
            return None
        saved = path/'runs'/(run['id']+'.json')
        if saved.is_symlink() or json.loads(saved.read_bytes()) != run:
            return None
        payload = [run, list(_returns(path,run))]
        return sha256(json.dumps(payload,sort_keys=True,allow_nan=False).encode()).hexdigest()
    except (KeyError,TypeError,ValueError,IndexError,OverflowError,AttributeError,OSError):
        return None


def review(path, runs, grant, context, task_id, revision, mode):
    if (set(grant) != {'source','approval','operator_confirmed','platen_return_review'}
            or grant['operator_confirmed'] is not True or not isinstance(grant['source'],str)
            or not isinstance(grant['approval'],str) or not re.fullmatch('[0-9a-f]{32}',grant['approval'])):
        raise Conflict('Expected bound UTM observation review.')
    source = runs.get(grant['source'])
    proof = evidence(path,source) if source else None
    if (not proof or grant['platen_return_review'] != proof or source['research'] != context
            or source['task_id'] != task_id or type(revision) is not int or source['revision'] != revision
            or mode != 'planning'):
        raise Conflict('UTM observation return could not be verified.')
    for row in runs.values():
        if (row.get('research') == context and row['task_id'] == task_id and row.get('retry_of') == source['id']
                and row.get('retry_approval') == grant['approval'] and row.get('platen_return_review') == proof):
            return source, row
    if any(r is not source and (r['started_at'] >= source['started_at']
           or (r.get('research') == context and r['task_id'] == task_id)) for r in runs.values()):
        raise Conflict('Intervening execution after UTM return.')
    return source, None
