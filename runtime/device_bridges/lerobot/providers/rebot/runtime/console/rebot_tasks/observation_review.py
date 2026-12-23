"""Bind a pre-grasp rejection and a completed empty return to one saved execution.

Worker logs do not carry the console run ID. Require a unique worker inside
the pickup node's exact execution window, the same request and camera, and
agreement with the complete event stream. A proof authorizes no motion by itself.
"""
from hashlib import sha256
import json
import math
from pathlib import Path
import re

from .model import to_xml
from .platen_review import _timestamp
from .return_review import observation_receipt
from .run_evidence import research_context
from .store import Conflict


PROOF = 'observation_return_proof'
NEXT_PROOF = 'observation_retry_proof'
_EVENTS = ['START', 'PICK_PLANNER_PRELOAD_START', 'PICK_PLANNER_PRELOAD',
           'TABLE_REGISTRATION', 'CAPTURE_READY', 'MTC_PRINTER_ARM_REJECTED',
           'PICK_EXECUTION', 'ERROR', 'FINISH']


def _read(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError('Expected original archive file.')
    return path.read_bytes()


def _workers(tree, start, end):
    for folder in tree.iterdir():
        if not re.fullmatch(r'\d{8}-\d{6}-[a-f0-9]{6}', folder.name):
            continue
        if folder.is_symlink():
            continue
        path = folder/'events.jsonl'
        if path.is_symlink() or not path.is_file():
            continue
        with path.open('rb') as stream:
            first = stream.readline()
            if first and start <= json.loads(first)['timestamp'] <= end:
                yield folder, first + stream.read()


def _rejected_plans(rows, run):
    """Recognize only pre-entry placement searches followed by the single exterior return."""
    names = [r['event'] for r in rows]
    prefix = _EVENTS[:5] + ['SPECIMEN_COLLISION', 'MTC_PRINTER_IK_SCREENED']
    if (names[:len(prefix)] != prefix or names[-4:] != _EVENTS[-4:]
            or run['snapshot']['root']['children'][2]['params']['mtc']['grasp_profile'] != 'weigh_transfer'):
        return False
    if (set(rows[-3]) != {'event','timestamp','status','code','moveit_code'}
            or set(rows[-2]) != {'event','timestamp','message'}
            or set(rows[-1]) != {'event','timestamp','phase','detail'}):
        return False
    sizes, ik = rows[5]['dimensions_m'], rows[6]
    if (len(sizes) != 3 or not all(type(v) in (int, float) and math.isfinite(v) and v > 0 for v in sizes)
            or type(ik['queries']) is not int or ik['queries'] <= 0 or type(ik['candidates']) is not int):
        return False
    if names == prefix + _EVENTS[-4:]:
        # No IK candidate reached the placement planner. The common trace
        # checks still require the native job-bound empty HOME attestation.
        return ik['candidates'] == 0
    attempts = rows[len(prefix)+1:-4]
    geometry = rows[len(prefix)]
    counts = (geometry['candidates'], geometry['retained'], geometry['unique_contacts'])
    if (not attempts or names != prefix + ['MTC_PLACEMENT_GEOMETRY_SCREENED']
            + ['MTC_GRASP_PLACEMENT_REJECTED'] * len(attempts) + _EVENTS[-4:]
            or not all(type(v) is int and v > 0 for v in counts)
            or not len(attempts) <= geometry['retained'] <= geometry['candidates'] <= ik['candidates']
            or geometry['unique_contacts'] > geometry['candidates']):
        return False
    return (all(set(r) == {'event','timestamp','candidate','reason'}
                and type(r['candidate']) is int and 0 <= r['candidate'] < ik['candidates']
                and isinstance(r['reason'], str) and r['reason'].strip() for r in attempts)
            and len({r['candidate'] for r in attempts}) == len(attempts)
            and any(r['reason'] == rows[-4]['reason'] for r in attempts))


def _trace(tree, run, pick, arm):
    start, end = [_timestamp(e['time']) for e in run['events'][5:7]]
    (folder, raw), = _workers(tree, start, end)
    rows = [json.loads(line) for line in raw.splitlines()]
    times = [start, *(row['timestamp'] for row in rows), end]
    planned = [r['event'] for r in rows] != _EVENTS
    if ((planned and not _rejected_plans(rows, run))
            or not all(a <= b for a,b in zip(times, times[1:]))):
        raise ValueError('Incomplete or out-of-order observation.')
    surface = pick['params']['source']
    manifest = _read(folder/'manifest.json')
    doc = json.loads(manifest)
    req = doc['mtc_transfer']
    if (doc['schema'] != 'grasp_search_run.v1' or doc['arm'] != arm
            or doc['grasp_backend'] != pick['params']['vision_backend']
            or doc['region'] != rows[0]['region'] or doc['region']['surface'] != surface
            or rows[0]['operation'] != 'mtc_transfer_run' or rows[3]['surface'] != surface
            or req['side'] != arm or req['node_id'] != pick['id'] or req['project_id'] != run['task_id']
            or type(req['revision']) is not int or req['revision'] != run['revision']
            or not re.fullmatch('[0-9a-f]{32}',req['job_id'])
            or any(req[k] != pick['params'][k] for k in ('operation','source','destination','vision_backend','mtc'))):
        raise ValueError('Worker does not match the saved pickup request.')

    # The native owner reports empty_home only after verifying the return
    # pose, open gripper, no attachment and no unresolved motion. A failed
    # plan alone never proves this. Older no-candidate traces lack this field.
    outcomes = [(i, e['motion_outcome']) for i, e in enumerate(run['events']) if 'motion_outcome' in e]
    if (planned or outcomes) and outcomes != [(6, dict(phase='empty_home', job_id=req['job_id']))]:
        raise ValueError('No verified empty return for this planning job.')
    capture = rows[4]
    rejected, home, error, finish = rows[-4:]
    camera = folder/('printer-specimen-'+arm)
    # Host and read-only container mounts have different prefixes.
    if camera.is_symlink() or Path(capture['source']).parts[-3:] != camera.parts[-3:]:
        raise ValueError('Capture belongs to another worker.')
    metadata, result = [_read(camera/name) for name in ('metadata.json', 'result.json')]
    info, inference = json.loads(metadata), json.loads(result)
    if (not info['serial'] or info['serial'] != doc['camera_serial'] or info['hardware_fault'] != ''
            or info['side'] != arm or not info['frame'] == inference['frame'] == arm+'_camera_color_optical_frame'
            or not rows[0]['timestamp'] <= info['frame_received_time'] <= info['time'] <= capture['timestamp']
            or type(capture['points']) is not int or capture['points'] <= 0
            or inference['executable'] is not False or inference['target_filtered'] is not True
            or type(inference['displayed_candidates']) is not int
            or (inference['displayed_candidates'] <= 0 if planned else inference['displayed_candidates'] != 0)):
        raise ValueError('Observation does not match the rejected operation.')

    # The only trajectory here is the preplanned return after rejection.
    # Match the two owners' reports, but never key eligibility on detector prose.
    detail = f"Printer pickup unavailable: {arm}: " + rejected['reason']
    if (set(rejected) != {'event','timestamp','side','printer','reason'} or not rejected['reason']
            or rejected['side'] != arm or rejected['printer'] != surface
            or any(type(home[k]) is not int for k in ('status','code','moveit_code'))
            or (home['status'],home['code'],home['moveit_code']) != (4,1,1)
            or finish['phase'] != 'FAILED' or not finish['detail'] == error['message'] == detail
            or run['events'][6]['message'] != 'MTC transfer FAILED: ' + detail):
        raise ValueError('Unconfirmed exterior return.')
    return [folder.name, *(sha256(v).hexdigest() for v in (manifest, raw, metadata, result))]


def evidence(path, run):
    """An unlinked initial failure never consumes another execution's proof."""
    return _evidence(path, run, None)


def _evidence(path, run, parent_proof):
    try:
        if (not run or run['status'] != 'FAILED' or run['mode'] != 'planning' or run['plan_only'] is not False
                or type(run['revision']) is not int or type(run['pause_revision']) is not int
                or run['pause_revision'] != 0 or run['pause_state'] != 'RUNNING'
                or not re.fullmatch('[0-9a-f]{32}',run['id']) or run['task_id'] != run['snapshot']['id']
                or research_context(run['research'])['target'] != 'physical' or not run['research']['print_job_id']
                or any(k in run for k in ('attachment','measurements','pickup_execution','resolved_at',
                    'utm_placement','utm_removal','measurement_error',
                    'empty_return_review','platen_return_review',NEXT_PROOF))):
            return None
        if parent_proof is None:
            if any(k in run for k in ('retry_of', 'retry_approval', PROOF)):
                return None
        elif run.get(PROOF) != parent_proof:
            return None
        root = run['snapshot']['root']
        view, pick, transfer = root['children']
        p, dest = pick['params'], transfer['params']
        arm = p['arm']
        if (root['type'] != 'Sequence' or view['type'] != 'MtcTask'
                or not pick['type'] == transfer['type'] == 'MtcTransfer'
                or any(n['children'] or n['params']['operation'] != 'run' for n in root['children'])
                or arm not in ('left','right') or p['source'] != 'printer_'+arm
                or p['destination'] != 'held_home' or p['vision_backend'] != 'graspnet'
                or view['params']['mtc_task']['group'] != arm+'_arm' or view['params'].get('vision_backend')
                or dest['source'] != 'held' or dest['arm'] != arm or dest['destination'] != 'utm_platen'
                or not observation_receipt(run,run['started_at'])
                or any(type(row['seq']) is not int for row in run['events'])):
            return None
        saved = _read(path/'runs'/(run['id']+'.json'))
        xml = to_xml(run['snapshot'], execution_revision=run['revision'])
        if json.loads(saved) != run or sha256(xml.encode()).hexdigest() != run['xml_sha256']:
            return None
        tree = Path('/workspace/.runtime/grasp-search') if path == Path('/data') else path.parent/'grasp-search'
        packet = ['observation_return.v1',sha256(saved).hexdigest(),_trace(tree,run,pick,arm)]
        return sha256(json.dumps(packet,sort_keys=True,allow_nan=False).encode()).hexdigest()
    except (OSError,KeyError,TypeError,ValueError,IndexError,AttributeError,OverflowError):
        return None


def _chain(path, runs, source):
    """Re-authenticate every failed attempt in chronological order, including its complete worker trace."""
    try:
        current, rows, ids, jobs, approvals = source, [], set(), set(), set()
        while True:
            ident = current['id']
            if ident in ids or runs[ident] is not current:
                return None
            ids.add(ident)
            rows.append(current)
            if 'retry_of' not in current:
                break
            parent = runs[current['retry_of']]
            approval = current['retry_approval']
            if (not re.fullmatch('[0-9a-f]{32}', approval) or approval in approvals
                    or current['retry_of'] != parent['id']
                    or any(current[k] != parent[k] for k in
                           ('task_id', 'revision', 'mode', 'research', 'xml_sha256', 'snapshot'))
                    or not _timestamp(parent['finished_at']) < _timestamp(current['started_at'])):
                return None
            approvals.add(approval)
            current = parent
        if ids & approvals:
            return None
        proof = None
        for row in reversed(rows):
            proof = _evidence(path, row, proof)
            if not proof:
                return None
            if len(rows) > 1:
                # Even a legacy ancestor must prove a separate empty return for this chain.
                outcome = row['events'][6]['motion_outcome']
                if outcome['phase'] != 'empty_home' or outcome['job_id'] in jobs:
                    return None
                jobs.add(outcome['job_id'])
        return proof, rows[-1], ids, approvals
    except (KeyError, TypeError, ValueError, IndexError, AttributeError, OverflowError, OSError):
        return None


def _uninterrupted(runs, chain, approval=None):
    _, first, ids, approvals = chain
    if approval in ids or approval in approvals:
        return False
    try:
        for key, row in runs.items():
            if key in ids:
                continue
            if ((approval is not None and row.get('retry_approval') == approval)
                    or row.get('retry_approval') in approvals or row.get('retry_of') in ids
                    or (row.get('research') == first['research'] and row['task_id'] == first['task_id'])
                    or not _timestamp(row['started_at']) <= _timestamp(row['finished_at']) < _timestamp(first['started_at'])):
                return False
        return True
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError, OSError):
        return False


def next_proof(path, runs, source):
    """Expose the latest failure proof separately from the previous grant carried by this run."""
    if source.get('status') != 'FAILED' or PROOF not in source or not source.get('retry_of'):
        return None
    chain = _chain(path, runs, source)
    return chain[0] if chain and _uninterrupted(runs, chain) else None


def review(path,runs,grant,context,task_id,revision,mode):
    if (set(grant) != {'source','approval','operator_confirmed',PROOF}
            or grant['operator_confirmed'] is not True or not isinstance(grant['source'],str)
            or not isinstance(grant['approval'],str) or not re.fullmatch('[0-9a-f]{32}',grant['approval'])):
        raise Conflict('Expected an operator-reviewed observation return.')
    source = runs.get(grant['source'])
    chain = _chain(path, runs, source)
    proof = chain[0] if chain else None
    if (not proof or proof != grant[PROOF] or source['id'] != grant['source']
            or source['research'] != context or source['task_id'] != task_id
            or type(revision) is not int or source['revision'] != revision or mode != 'planning'):
        raise Conflict('Observation return could not be verified.')
    for row in runs.values():
        if (row.get('retry_of') == source['id'] and row.get('retry_approval') == grant['approval']
                and row.get(PROOF) == proof and row.get('research') == context and row['task_id'] == task_id
                and row['revision'] == revision and row['xml_sha256'] == source['xml_sha256']):
            return source,row
    if not _uninterrupted(runs, chain, grant['approval']):
        raise Conflict('Intervening execution or consumed approval after observation.')
    return source,None
