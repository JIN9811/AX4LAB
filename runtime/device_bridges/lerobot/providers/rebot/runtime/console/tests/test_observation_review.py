"""Recovery of an observed rejection before pickup uses no hardware."""
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from rebot_tasks.model import to_xml
from rebot_tasks.runs import RunController
from rebot_tasks.store import Conflict


def stamp(n):
    return datetime.fromtimestamp(n, timezone.utc).isoformat()


def write(path, value):
    path.write_text(json.dumps(value))


def fixture(tmp_path, arm='right'):
    task = json.loads((Path(__file__).parents[1]/'examples'/f'printer-scale-utm-{arm}.json').read_text())
    task['id'] = 'custom'
    root = task['root']
    view, pick, _ = root['children']
    rid, vid, pid = root['id'], view['id'], pick['id']
    surface = 'printer_' + arm
    research = dict(run_id='experiment-run', experiment_id='experiment', target='physical',
                    specimen_id='specimen', loop_id='loop-0', print_job_id='job')
    reason = 'unseen detector wording'
    detail = f'Printer pickup unavailable: {arm}: {reason}'
    failure = 'MTC transfer FAILED: ' + detail
    message = pid + ': ' + failure
    steps = [('', 'RUNNING', 'Planning and native MTC execution'), (rid,'RUNNING',''),
             (vid,'RUNNING',''), (vid,'SUCCESS',f'MTC executed 4 stages for {arm}_arm'),
             (vid,'SUCCESS',''), (pid,'RUNNING',''), (pid,'FAILURE',failure),
             (pid,'FAILURE',''), (vid,'IDLE',''), (pid,'IDLE',''), (rid,'FAILURE',''),
             (rid,'IDLE',''), ('','FAILURE',message)]
    events = [dict(seq=i, time=stamp(i*10), node_id=node, status=status, message=msg)
              for i,(node,status,msg) in enumerate(steps, 1)]
    run = dict(id='a'*32, task_id=task['id'], revision=13, research=research, snapshot=deepcopy(task),
               mode='planning', plan_only=False, status='FAILED', pause_revision=0, pause_state='RUNNING',
               started_at=stamp(1), finished_at=stamp(135), events=events, error=message, message=message,
               node_states={rid:'FAILURE', vid:'SUCCESS', pid:'FAILURE'},
               xml_sha256=sha256(to_xml(task, execution_revision=13).encode()).hexdigest())
    path = tmp_path/'console'
    (path/'runs').mkdir(parents=True)
    write(path/'runs'/(run['id']+'.json'), run)
    folder = tmp_path/'grasp-search'/'19700101-000101-abcdef'
    camera = folder/('printer-specimen-'+arm)
    camera.mkdir(parents=True)
    region = dict(surface=surface)
    request = dict(project_id=task['id'], revision=13, side=arm, source=surface, node_id=pid,
                   destination='held_home', operation='run', vision_backend='graspnet',
                   mtc=pick['params']['mtc'], job_id='c'*32)
    write(folder/'manifest.json', dict(schema='grasp_search_run.v1', region=region, arm=arm,
          camera_serial='123', grasp_backend='graspnet', mtc_transfer=request))
    frame = arm+'_camera_color_optical_frame'
    write(camera/'metadata.json', dict(serial='123', side=arm, frame=frame, time=63.8,
                                      frame_received_time=63.5, hardware_fault=''))
    write(camera/'result.json', dict(displayed_candidates=0, target_filtered=True,
                                      frame=frame, executable=False))
    rows = [dict(event='START', operation='mtc_transfer_run',region=region),
            dict(event='PICK_PLANNER_PRELOAD_START'),dict(event='PICK_PLANNER_PRELOAD'),
            dict(event='TABLE_REGISTRATION',surface=surface),
            dict(event='CAPTURE_READY',source=str(camera),points=100),
            dict(event='MTC_PRINTER_ARM_REJECTED',printer=surface,side=arm,reason=reason),
            dict(event='PICK_EXECUTION',status=4,code=1,moveit_code=1),
            dict(event='ERROR',message=detail),dict(event='FINISH',phase='FAILED',detail=detail)]
    for i,row in enumerate(rows,61):
        row.update(timestamp=i)
    trace(folder, rows)
    store = Mock(path=path)
    store.get.return_value = dict(task=task, revision=13)
    rt = Mock()
    rt.teaching_status.return_value = dict(recording=False)
    rt.health.return_value = dict(connected=True,ready=True,busy=False,unresolved=False,mode='planning',
        attachment=None,recovery_required=False,execution_recovery=dict(state='ready', home_hold=True))
    ctrl = RunController(store,rt)
    return ctrl, (run['task_id'],13,'planning',research), run, folder, camera, rows


def trace(folder,rows):
    (folder/'events.jsonl').write_text(''.join(json.dumps(row)+'\n' for row in rows))


def grant(ctrl, run):
    proof = ctrl.get(run['id'])['observation_return_proof']
    assert len(proof) == 64
    return dict(source=run['id'], approval='b'*32, operator_confirmed=True, observation_return_proof=proof)


@pytest.mark.parametrize('arm',['left','right'])
def test_same_scope_once_even_after_restart(tmp_path,arm):
    ctrl,args,run,*_ = fixture(tmp_path,arm)
    token = grant(ctrl,run)
    assert ctrl.start(*args)['id'] == run['id']
    ctrl.runtime.start.assert_not_called()
    retry = ctrl.start(*args,scene_retry=token)
    assert retry['retry_of'] == run['id'] and retry['retry_approval'] == token['approval']
    assert retry['xml_sha256'] == run['xml_sha256']
    assert retry['observation_return_proof'] == token['observation_return_proof']
    assert ctrl.start(*args,scene_retry=token)['id'] == retry['id']
    ctrl._done(retry['id'],'FAILED','terminal failure')
    ctrl = RunController(ctrl.store,ctrl.runtime)
    assert ctrl.start(*args,scene_retry=token)['id'] == retry['id']
    with pytest.raises(Conflict):
        ctrl.start(*args,scene_retry=dict(token,approval='d'*32))
    ctrl.runtime.start.assert_called_once()


@pytest.mark.parametrize('what',[
    'foreign', 'intervening', 'earlier', 'active', 'new_task', 'stale_home', 'fault', 'attached',
    'unconfirmed','lost_receipt','wrong_job','wrong_rev','bad_proof','reused_approval','extra_field',
    'wrong_arm','stale_camera','camera_fault','candidate','changed_result','other_worker','lost_event',
    'duplicate_worker','extra_move','out_of_order','home_missing','home_failure','home_bool',
    'transfer_reached','measurement','pause','retry','changed_xml','trace_symlink','false_return',
    'time_unknown','other_target','overlap','unknown_outcome','missing_manifest_duplicate','wrong_worker',
    'missing_metadata','old_approval','unresolved','not_ready','missing_candidate_count',
])
def test_incomplete_or_changed_proof_does_not_dispatch(tmp_path,what):
    ctrl,args,run,folder,camera,rows = fixture(tmp_path)
    token = grant(ctrl,run)
    health = ctrl.runtime.health.return_value
    if what == 'foreign': args = (*args[:3],dict(args[3],run_id='foreign'))
    if what == 'wrong_job': args = (*args[:3],dict(args[3],print_job_id='wrong'))
    if what == 'wrong_rev': args = (args[0],14,*args[2:])
    if what == 'intervening': ctrl.runs['new'] = dict(run,id='new',started_at=stamp(145),research={})
    if what == 'earlier': ctrl.runs['old'] = dict(run,id='old',started_at=stamp(0),finished_at=stamp(.5))
    if what == 'time_unknown': ctrl.runs['old'] = dict(run,id='old',research={},started_at='invalid')
    if what == 'overlap': ctrl.runs['old'] = dict(run,id='old',research={},started_at=stamp(0))
    if what == 'unknown_outcome': ctrl.runs['old'] = dict(run,id='old',research={},finished_at=None)
    if what == 'other_target': health['environment']='isaac_sim'
    if what == 'unresolved': health['unresolved']=True
    if what == 'not_ready': health['ready']=False
    if what == 'old_approval': token['approval']=run['id']
    if what == 'missing_metadata': (camera/'metadata.json').unlink()
    if what == 'wrong_worker': rows[4]['source']='/foreign/worker/printer-specimen-right'
    if what == 'missing_candidate_count':
        f=camera/'result.json'
        doc=json.loads(f.read_bytes());doc.pop('displayed_candidates');write(f,doc)
    if what == 'active': ctrl.active='other'
    if what == 'new_task': ctrl.store.get.return_value['task']['root']['children'][0]['params']['velocity']=.17
    if what == 'stale_home': health['execution_recovery'].pop('home_hold')
    if what == 'fault': health['recovery_required']=True
    if what == 'attached': health['attachment']='payload'
    if what == 'unconfirmed': token.update(operator_confirmed=False)
    if what == 'reused_approval': ctrl.runs['old'] = dict(run,id='old',started_at=stamp(0),finished_at=stamp(.5),research={},retry_approval=token['approval'])
    if what == 'extra_field': token['platen_return_review']='x'
    if what == 'bad_proof': token['observation_return_proof']='f'*64
    if what == 'lost_receipt': (ctrl.path/(run['id']+'.json')).unlink()
    if what == 'lost_event': rows.pop(3)
    if what == 'extra_move': rows.insert(5,dict(rows[6],timestamp=65.5))
    if what == 'home_missing': rows.pop(6)
    if what == 'home_failure': rows[6]['status']=6
    if what == 'home_bool': rows[6]['code']=True
    if what == 'out_of_order': rows[3]['timestamp']=78
    if what == 'false_return': rows[5]['return_sent']=False
    if what == 'wrong_arm': rows[5]['side']='left'
    if what == 'trace_symlink':
        (folder/'events.jsonl').rename(folder/'other')
        (folder/'events.jsonl').symlink_to(folder/'other')
    trace(folder, rows)
    if what in ('duplicate_worker','missing_manifest_duplicate'):
        from shutil import copytree
        other=copytree(folder,folder.with_name('19700101-000101-abcded'))
        if what=='missing_manifest_duplicate': (other/'manifest.json').unlink()
    if what == 'other_worker':
        f=folder/'manifest.json'
        data=json.loads(f.read_bytes());data['mtc_transfer']['project_id']='other';write(f,data)
    if what in ('stale_camera','camera_fault'):
        f=camera/'metadata.json'
        key,value=('time',54) if what=='stale_camera' else ('hardware_fault','fault')
        write(f,dict(json.loads(f.read_bytes()),**{key:value}))
    if what in ('candidate','changed_result'):
        f=camera/'result.json'
        if what=='candidate': write(f,dict(json.loads(f.read_bytes()),displayed_candidates=1))
        else: f.write_text(f.read_text()+'\n')
    if what in ('transfer_reached','measurement','pause','retry','changed_xml'):
        if what == 'transfer_reached': run['events'].append(run['events'][-1])
        if what == 'measurement': run['measurements']={}
        if what == 'pause': run['pause_revision']=1
        if what == 'retry': run['retry_of']='other'
        if what == 'changed_xml': run['xml_sha256']='0'*64
        ctrl.runs[run['id']] = run
        write(ctrl.path/(run['id']+'.json'),run)
    if what in ('transfer_reached','measurement','pause','retry','changed_xml','lost_event','home_bool',
                'extra_move','home_missing','home_failure','candidate','out_of_order','false_return',
                'wrong_arm','other_worker','stale_camera','camera_fault','duplicate_worker','trace_symlink',
                'missing_manifest_duplicate','missing_metadata','wrong_worker','missing_candidate_count'):
        assert 'observation_return_proof' not in ctrl.get(run['id'])
    with pytest.raises(Conflict):
        ctrl.start(*args,scene_retry=token)
    ctrl.runtime.start.assert_not_called()
    ctrl.runtime.prepare_pick.assert_not_called()


def planning_rejection(tmp_path, arm='left'):
    ctrl, args, run, folder, camera, rows = fixture(tmp_path, arm)
    job = json.loads((folder/'manifest.json').read_bytes())['mtc_transfer']['job_id']
    run['events'][6]['motion_outcome'] = dict(phase='empty_home', job_id=job)
    write(ctrl.path/(run['id']+'.json'), run)
    outcome = camera/'result.json'
    write(outcome, dict(json.loads(outcome.read_bytes()), displayed_candidates=149))
    reason = rows[5]['reason']
    # Parallel plan completions may be out of candidate order. Only the final
    # failure reason, not the last worker to finish, reaches the coordinator.
    rows[5:5] = [
        dict(event='SPECIMEN_COLLISION', dimensions_m=[.05]*3),
        dict(event='MTC_PRINTER_IK_SCREENED', queries=512, candidates=105),
        dict(event='MTC_PLACEMENT_GEOMETRY_SCREENED', candidates=105, retained=87, unique_contacts=35),
        dict(event='MTC_GRASP_PLACEMENT_REJECTED', candidate=6, reason=reason),
        dict(event='MTC_GRASP_PLACEMENT_REJECTED', candidate=2, reason='other planner diagnosis'),
    ]
    for i, row in enumerate(rows):
        row['timestamp'] = 61.5 + .6*i
    trace(folder, rows)
    return RunController(ctrl.store, ctrl.runtime), args, run, folder, camera, rows


@pytest.mark.parametrize('arm', ['left', 'right'])
def test_pregrasp_planning_return_uses_the_same_one_shot_review(tmp_path, arm):
    ctrl, args, run, *_ = planning_rejection(tmp_path, arm)
    token = grant(ctrl, run)
    assert ctrl.start(*args)['id'] == run['id']
    ctrl.runtime.start.assert_not_called()
    retry = ctrl.start(*args, scene_retry=token)
    assert retry['retry_of'] == run['id'] and retry['xml_sha256'] == run['xml_sha256']
    assert ctrl.start(*args, scene_retry=token)['id'] == retry['id']
    ctrl.runtime.start.assert_called_once()


@pytest.mark.parametrize('change', [
    'wrong_job', 'unverified', 'no_outcome', 'other_outcome', 'attach', 'measured', 'movement',
    'grip', 'missing_return', 'recovery', 'ambiguous', 'selected', 'not_screened', 'no_rejections',
    'no_candidates', 'unrelated_failure', 'duplicate', 'bad_index', 'missing_geometry', 'changed_task',
    'index_outside', 'invalid_volume', 'contradiction', 'early_return', 'stale_binding',
])
def test_pregrasp_planning_rejection_needs_a_bound_empty_home(tmp_path, change):
    ctrl, args, run, folder, camera, rows = planning_rejection(tmp_path)
    token = grant(ctrl, run)
    failed = run['events'][6]
    if change == 'wrong_job': failed['motion_outcome']['job_id'] = 'd'*32
    if change == 'unverified': failed['motion_outcome']['phase'] = 'return_unverified'
    if change == 'no_outcome': failed.pop('motion_outcome')
    if change == 'other_outcome': run['events'][7]['motion_outcome'] = dict(phase='motion_unknown')
    if change == 'attach': run['attachment'] = 'left_tcp:sample'
    if change == 'measured': run['measurements'] = {}
    if change == 'movement': rows.insert(9, dict(rows[-3], timestamp=rows[8]['timestamp']))
    if change == 'grip': rows.insert(9, dict(event='GRIP', timestamp=rows[8]['timestamp']))
    if change == 'missing_return': rows.pop(-3)
    if change == 'recovery': rows[-3]['code'] = -1
    if change == 'ambiguous': rows[-4]['return_sent'] = False
    if change == 'selected': run['pickup_execution'] = {}
    if change == 'not_screened': rows[7]['retained'] = 0
    if change == 'no_rejections': del rows[8:10]
    if change == 'no_candidates':
        path = camera/'result.json'
        write(path, dict(json.loads(path.read_bytes()), displayed_candidates=0))
    if change == 'unrelated_failure': rows[8]['reason'] = 'a separate request'
    if change == 'duplicate': rows[9]['candidate'] = rows[8]['candidate']
    if change == 'bad_index': rows[9]['candidate'] = True
    if change == 'index_outside': rows[9]['candidate'] = rows[6]['candidates']
    if change == 'invalid_volume': rows[5]['dimensions_m'][0] = 0
    if change == 'contradiction': rows[-3]['held'] = True
    if change == 'early_return': rows[-3]['timestamp'] = rows[8]['timestamp']
    if change == 'stale_binding':
        manifest = folder/'manifest.json'
        doc = json.loads(manifest.read_bytes())
        doc['mtc_transfer']['job_id'] = 'f'*32
        write(manifest, doc)
    if change == 'missing_geometry': rows.pop(5)
    if change == 'changed_task': run['snapshot']['root']['children'][0]['params']['velocity'] = .01
    trace(folder, rows)
    ctrl.runs[run['id']] = run
    write(ctrl.path/(run['id']+'.json'), run)
    assert 'observation_return_proof' not in ctrl.get(run['id'])
    with pytest.raises(Conflict):
        ctrl.start(*args, scene_retry=token)
    ctrl.runtime.start.assert_not_called()
    ctrl.runtime.prepare_pick.assert_not_called()


def ik_followup(tmp_path, ctrl, parent, n=2):
    """A separate pre-entry IK rejection, archived as the console would persist it."""
    previous = ctrl.get(parent['id'])
    proof = previous['observation_retry_proof' if 'retry_of' in parent else 'observation_return_proof']
    run = deepcopy(parent)
    job = f'{100+n:032x}'
    offset = (n-1)*160
    run.update(id=f'{n:032x}', retry_of=parent['id'], retry_approval=f'{200+n:032x}',
               observation_return_proof=proof, started_at=stamp(offset+1), finished_at=stamp(offset+135))
    for event in run['events']:
        event['time'] = stamp(offset+10*event['seq'])
    run['events'][6]['motion_outcome'] = dict(job_id=job, phase='empty_home')
    write(ctrl.path/(run['id']+'.json'), run)
    arm = run['snapshot']['root']['children'][1]['params']['arm']
    original = tmp_path/'grasp-search'/'19700101-000101-abcdef'
    folder = original.with_name(f'19700101-00010{n}-abcdef')
    camera = folder/('printer-specimen-'+arm)
    camera.mkdir(parents=True)
    doc = json.loads((original/'manifest.json').read_bytes())
    doc['mtc_transfer']['job_id'] = job
    write(folder/'manifest.json', doc)
    rows = [json.loads(line) for line in (original/'events.jsonl').read_text().splitlines()]
    del rows[7:10]
    rows[4]['source'] = str(camera)
    rows[6].update(candidates=0, queries=6)
    for row in rows:
        row['timestamp'] += offset
    trace(folder, rows)
    meta = json.loads((original/camera.name/'metadata.json').read_bytes())
    write(camera/'metadata.json', dict(meta, time=offset+63.8, frame_received_time=offset+63.5))
    result = json.loads((original/camera.name/'result.json').read_bytes())
    write(camera/'result.json', dict(result, displayed_candidates=1))
    ctrl = RunController(ctrl.store, ctrl.runtime)
    return ctrl, run, folder, rows


@pytest.mark.parametrize('arm', ['left', 'right'])
def test_repeated_empty_returns_preserve_incoming_grant_and_allow_one_new_request(tmp_path, arm):
    ctrl, args, run, *_ = planning_rejection(tmp_path, arm)
    parent_proof = grant(ctrl, run)['observation_return_proof']
    for n in (2, 3):
        ctrl, run, *_ = ik_followup(tmp_path, ctrl, run, n)
        detail = ctrl.get(run['id'])
        assert detail['observation_return_proof'] == parent_proof
        assert detail['observation_retry_proof'] != parent_proof
        parent_proof = detail['observation_retry_proof']
        assert 'observation_retry_proof' not in ctrl.list()[0]
        assert 'observation_retry_proof' not in ctrl.get(run['retry_of'])
    token = dict(source=run['id'], approval='e'*32, operator_confirmed=True,
                 observation_return_proof=parent_proof)
    for invalid in (dict(token, approval=f'{202:032x}'), dict(token, approval=run['retry_of']),
                    dict(token, observation_return_proof=run['observation_return_proof'])):
        with pytest.raises(Conflict):
            ctrl.start(*args, scene_retry=invalid)
    assert ctrl.start(*args)['id'] == run['id']
    ctrl.runtime.start.assert_not_called()
    result = ctrl.start(*args, scene_retry=token)
    assert result['retry_of'] == run['id'] and result['observation_return_proof'] == parent_proof
    assert result['xml_sha256'] == run['xml_sha256']
    assert ctrl.start(*args, scene_retry=token)['id'] == result['id']
    with pytest.raises(Conflict):
        ctrl.start(*args, scene_retry=dict(token, approval='f'*32))
    ctrl.runtime.start.assert_called_once()


@pytest.mark.parametrize('change', [
    'parent_missing', 'missing_link', 'changed_link', 'own_parent', 'duplicate_job', 'changed_arm',
    'parent_home', 'parent_trace', 'parent_file', 'new_approval', 'duplicate_approval', 'held',
    'pickup', 'other_motion', 'wrong_job', 'execution_unconfirmed', 'no_home', 'query', 'candidate',
    'bool', 'placement', 'other_scope', 'partial', 'intervening', 'unresolved', 'siblings', 'forged',
])
def test_followup_rejects_ambiguous_history_or_action(tmp_path, change):
    ctrl, args, parent, original, *_ = planning_rejection(tmp_path)
    ctrl, run, folder, rows = ik_followup(tmp_path, ctrl, parent)
    proof = ctrl.get(run['id'])['observation_retry_proof']
    token = dict(source=run['id'], approval='e'*32, operator_confirmed=True, observation_return_proof=proof)
    if change == 'missing_link': del run['retry_of']
    if change == 'changed_link': run['observation_return_proof'] = 'a'*64
    if change == 'own_parent': run['retry_of'] = run['id']
    if change == 'duplicate_job':
        doc = json.loads((folder/'manifest.json').read_bytes())
        doc['mtc_transfer']['job_id'] = run['events'][6]['motion_outcome']['job_id'] = 'c'*32
        write(folder/'manifest.json', doc)
    if change == 'changed_arm': run['snapshot']['root']['children'][1]['params']['arm'] = 'right'
    if change == 'parent_home': parent['events'][6]['motion_outcome']['phase'] = 'return_unverified'
    if change == 'parent_trace': (original/'events.jsonl').unlink()
    if change == 'new_approval': run['retry_approval'] = parent['id']
    if change == 'duplicate_approval':
        ctrl.runs['other'] = dict(id='other', started_at=stamp(0), finished_at=stamp(.5), retry_approval=run['retry_approval'])
    if change == 'held': run['attachment'] = 'object'
    if change == 'pickup': run['pickup_execution'] = {}
    if change == 'other_motion': rows.insert(7, dict(rows[-3], timestamp=rows[6]['timestamp']))
    if change == 'wrong_job': run['events'][6]['motion_outcome']['job_id'] = 'f'*32
    if change == 'execution_unconfirmed': rows[-3]['moveit_code'] = 0
    if change == 'no_home': del run['events'][6]['motion_outcome']
    if change == 'query': rows[6]['queries'] = 0
    if change == 'candidate': rows[6]['candidates'] = 1
    if change == 'bool': rows[6]['candidates'] = False
    if change == 'placement': rows.insert(7, dict(event='MTC_PLACEMENT_GEOMETRY_SCREENED', timestamp=rows[6]['timestamp']))
    if change == 'other_scope': run['research']['specimen_id'] = 'other'
    if change == 'partial': del run['retry_approval']
    if change == 'intervening': ctrl.runs['other'] = dict(id='other', started_at=stamp(140), finished_at=stamp(150))
    if change == 'unresolved': ctrl.runs['other'] = dict(id='other', started_at=stamp(0), finished_at=None)
    if change == 'siblings':
        ctrl.runs['other'] = dict(id='other', started_at=stamp(0), finished_at=stamp(.5), retry_of=parent['id'])
    if change == 'forged': run['observation_retry_proof'] = proof
    trace(folder, rows)
    for row in (parent, run):
        ctrl.runs[row['id']] = row
        write(ctrl.path/(row['id']+'.json'), row)
    if change == 'parent_missing': del ctrl.runs[parent['id']]
    if change == 'parent_file': (ctrl.path/(parent['id']+'.json')).unlink()
    assert 'observation_retry_proof' not in ctrl.get(run['id'])
    with pytest.raises(Conflict):
        ctrl.start(*args, scene_retry=token)
    ctrl.runtime.start.assert_not_called()
    ctrl.runtime.prepare_pick.assert_not_called()
