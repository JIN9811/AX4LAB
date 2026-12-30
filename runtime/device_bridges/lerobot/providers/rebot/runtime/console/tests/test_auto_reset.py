"""Only local stores and fake endpoints. No device connections."""
from contextlib import nullcontext
from pathlib import Path
import json
import time

import pytest

from rebot_tasks.auto_reset import AutoReset
from rebot_tasks.model import to_xml, from_xml
from rebot_tasks.store import TaskStore


def task(name):
    return json.loads((Path(__file__).parents[1]/'examples'/(name+'.json')).read_text())


def make_series(tmp_path, events):
    store = TaskStore(tmp_path)
    def save(name):
        document = task(name)
        saved = store.save(name, document, None)
        return dict(task_id=name, revision=saved['revision'])
    steps = [dict(save('printer-scale-utm-'+side),reset=save('reset-utm-'+side)) for side in ('left','right')]
    request = dict(steps[0], num_episodes=4, sequence=steps, instruction='X PICK',
                   group_instructions={'axis_pick':'X PICK','home':'HOMEPOSE'})
    class Endpoint:
        def __init__(self):
            self.runtime = self
            self.state = dict(state='idle', projects={'unfiled':dict(saved=1)}, takes=[], datasets=[])
            self.rc = 'SUCCEEDED'
        def health(self):
            return dict(connected=True, ready=True, busy=False)
        def current(self):
            return None
        def start(self, name, revision, mode, expected_calls):
            events.append(name)
            if self.state['state']=='armed':
                assert name == self.state['task_id']
                self.state.update(state='idle',takes=[dict(id=name,state='review',package='p',dataset_id='d')],
                                  datasets=[dict(repo_id='d',ready=True)])
                self.state['projects']['unfiled']['saved']+=1
            return dict(id=name,status=self.rc)
        def recorder(self, data):
            if data['command']=='arm':
                events.append(('arm',data['task_id'],data.get('instruction')))
                assert data['auto_export'] and self.state['state']=='idle'
                self.state.update(state='armed',project_id='unfiled',arm_id='nonce',task_id=data['task_id'])
            return self.state
    endpoint = Endpoint()
    return AutoReset(store,endpoint,endpoint.recorder,nullcontext),endpoint,request


def wait(series):
    for _ in range(150):
        if not series.status()['active']:
            return series.status()
        time.sleep(.01)
    raise AssertionError(series.status())


@pytest.mark.parametrize('case,attempts', [
    ('fresh',2), ('twice',2), ('other_job',1), ('held',1), ('other_run',1),
    ('completed_plan',1), ('unavailable',1), ('not_home',1), ('stopped',1), ('place_reached',1),
])
def test_reset_rescans_once_only_for_its_empty_pregrasp_return(tmp_path, case, attempts):
    events = []
    series, endpoint, packet = make_series(tmp_path, events)
    packet.update(num_episodes=2, reset_first=True)
    reset = packet['reset']['task_id']
    normal = endpoint.start
    endpoint.health = lambda: dict(ready=True, execution_recovery=dict(home_hold=case!='not_home'))
    endpoint.mtc_transfer_status = lambda: dict(
        available=case!='unavailable', run_id='different' if case=='other_run' else 'r',
        job_id='p', phase='FAILED', source='utm_platen', destination='held_home',
        assigned_side='left', operation='run', plan_complete=case=='completed_plan', held=case=='held',
        empty_home=dict(job_id='old' if case=='other_job' else 'p', side='left'))

    def scan(name, *args, **kwargs):
        if name != reset or events.count(reset):
            if case != 'twice' or events.count(reset) >= 2:
                return normal(name, *args, **kwargs)
        events.append(name)
        nodes = {'pick':'SUCCESS', 'utm-held-home':'FAILURE'}
        if case=='place_reached':
            nodes['place-on-bed']='RUNNING'
        if case=='stopped':
            series.stop(series.status()['id'])
        return dict(id='r', status='FAILED', node_states=nodes,
                    error='UTM platen pickup unavailable: left: MTC planning failed: Move to the Grasp Pose')
    endpoint.start = scan
    series.start(packet,endpoint.state)
    result = wait(series)
    assert events.count(reset) == attempts
    assert result['saved'] == (2 if case=='fresh' else 1)
    assert result['phase'] == ('complete' if case=='fresh' else 'failed')
    assert result.get('rescans',0) == attempts-1


@pytest.mark.parametrize('stage', ['idle','finalizing','holding'])
def test_missing_camera_keeps_the_same_slot_and_resets_after_home(tmp_path, stage):
    events = []
    series, endpoint, packet = make_series(tmp_path, events)
    packet.update(num_episodes=2)
    name=packet['task_id']
    original=endpoint.start
    def interrupted(task_id, *args, **kwargs):
        events.append(task_id)
        endpoint.start=original
        endpoint.state.update(state='finalizing' if stage=='finalizing' else 'idle', id='lost',
            interrupted_cameras=['left_wrist'], takes=[dict(id='lost', project_id='unfiled',
            run_status='SUCCEEDED', state='incomplete', metadata={'interrupted_cameras':['left_wrist']})])
        return dict(id='lost',status='SUCCEEDED')
    endpoint.start=interrupted
    endpoint.health=lambda: dict(ready=True,execution_recovery=dict(home_hold=stage!='holding'))
    streams={'d405_left':dict(mode='connected',state='error')}
    endpoint.camera_status=lambda:dict(cameras=streams)
    def reconnect(key,mode):
        events.append((key,mode))
        streams[key]['state']='streaming'
        endpoint.state.pop('id',None)
    endpoint.configure_camera=reconnect
    original_station=series._station
    def station():
        snap=original_station().copy()
        if snap['state']=='finalizing':
            endpoint.state['state']='idle'
        return snap
    series._station=station
    series.start(packet,endpoint.state)
    result=wait(series)
    if stage=='holding':
        assert result['phase']=='failed' and result['saved']==1 and events[-1]==name
    else:
        assert result['phase']=='complete' and result['saved']==2 and result['retakes']==1
        assert events[-4:]==[('d405_left','connected'),packet['reset']['task_id'],('arm',name,'X PICK'),name]


def test_warm_reconnect_only_requested_managed_streams(tmp_path):
    events=[]
    series, endpoint, _=make_series(tmp_path,events)
    streams=dict(d405_left=dict(mode='disabled',state='error'),d405_right=dict(mode='connected',state='error'),
                 d555=dict(mode='connected',state='error'))
    endpoint.camera_status=lambda:dict(cameras=streams)
    def connect(key,mode):
        events.append((key,mode))
        streams[key]['state']='streaming'
    endpoint.configure_camera=connect
    series._reconnect_cameras(['front','left_wrist'])
    assert events==[('d555','connected')]
    series.stopping.set()
    series._reconnect_cameras(['right_wrist'])
    assert len(events)==1


@pytest.mark.parametrize('failure', ['empty', 'other-run', 'contact', 'stopped'])
def test_only_confirmed_empty_table_miss_recovers_and_retries_same_episode(tmp_path, failure):
    from rebot_tasks.auto_reset import table_return_message
    def document(root):
        return dict(schema_version=1, id='demo', name='Demo', description='', root=root, layout={})

    events = []
    series, endpoint, packet = make_series(tmp_path, events)
    task_id = packet['task_id']
    saved = series.store.save('demo', document(dict(id='pick', type='MtcTransfer', label='Pick',
        children=[], params=dict(arm='auto', source='table', destination='utm_platen', operation='run'))), None)
    packet.update(num_episodes=2, table_recovery=dict(task_id='demo', revision=saved['revision']))
    start = endpoint.start

    def miss(name, *args, **kwargs):
        events.append(name)
        endpoint.start = start
        endpoint.state.update(state='idle', id=None)
        if failure == 'stopped':
            series.stop(series.status()['id'])
        msg = table_return_message('wrong' if failure == 'other-run' else name)
        return dict(id=name,status='FAILED',error='transfer: MTC transfer FAILED: ' +
                    ('Contact uncertain' if failure == 'contact' else msg))

    endpoint.start = miss
    endpoint.health = lambda: dict(connected=True, ready=True, busy=False, execution_recovery=dict(home_hold=True))
    endpoint.mtc_transfer_status = lambda: dict(run_id=task_id, home_reached=True, table_point_m=[.345,.085,0],
        specimen_tracking=dict(observed_at=time.time(), targets=dict(table=[.34,.09,.04])))
    series.start(packet, endpoint.state)
    status = wait(series)
    if failure == 'empty':
        assert status['phase'] == 'complete' and status['saved'] == 2 and status['recoveries'] == 1
        assert events == [('arm', task_id, 'X PICK'), task_id, 'demo', 'reset-utm-left',
                          ('arm', task_id, 'X PICK'), task_id]
    else:
        assert status['saved'] == 1 and status['recoveries'] == 0
        assert events == [('arm', task_id, 'X PICK'), task_id]


@pytest.mark.parametrize('completed_plan', [False, True])
def test_restored_idle_gap_before_home_recording_reobserves_without_reset(tmp_path, completed_plan):
    events = []
    series, endpoint, packet = make_series(tmp_path, events)
    first = packet['sequence'][0]
    name = first['task_id']
    saved = series.store.get(name)
    saved['task']['root']['children'][1]['params']['mtc']['start_from_home'] = True
    first['revision'] = series.store.save(name,saved['task'],saved['revision'])['revision']
    packet.update(num_episodes=2, revision=first['revision'])
    original = endpoint.start

    def cancel_before_motion(task_id, *args, **kwargs):
        events.append(task_id)
        endpoint.start = original
        endpoint.state.update(state='idle')
        return dict(id='unstarted',status='FAILED',started_at='2026-12-29T20:02:03+00:00',
                    error='printer-held-home: MTC transfer interrupted by planning owner health: motor fault: left: Stale motor position feedback')

    endpoint.start = cancel_before_motion
    endpoint.health = lambda: dict(connected=True,ready=True,busy=False,execution_recovery=dict(home_hold=True))
    endpoint.settle_idle_feedback = lambda stopping: None
    endpoint.feedback_restored_since = lambda since: True
    endpoint.mtc_transfer_status = lambda: dict(run_id='unstarted',phase='CANCELED',source='printer_left',
        plan_complete=completed_plan,held=False,start_from_home=True)
    series.start(packet,endpoint.state)
    status = wait(series)
    if completed_plan:
        assert status['phase'] == 'failed' and status['saved'] == 1
        assert events == [('arm',name,'X PICK'),name]
    else:
        assert status['phase'] == 'complete' and status['replans'] == 1
        assert events == [('arm',name,'X PICK'),name] * 2


def test_each_reset_uses_the_next_source_and_never_enters_training(tmp_path):
    events = []
    series, endpoint, packet = make_series(tmp_path,events)
    series.start(packet,endpoint.state)
    status = wait(series)
    assert status['phase']=='complete' and status['saved']==4
    left,right = (x['task_id'] for x in packet['sequence'])
    assert events == [('arm',left,'X PICK'),left,'reset-utm-right',('arm',right,None),right,
                      'reset-utm-left',('arm',left,'X PICK'),left]


def test_handoff_waits_for_busy_status_to_follow_terminal_result(tmp_path):
    events = []
    series, endpoint, packet = make_series(tmp_path, events)
    states = iter([True, True, False])
    def health():
        busy = next(states)
        events.append(('busy', busy))
        return dict(connected=True, ready=not busy, busy=busy)
    endpoint.health = health
    series.start(dict(packet, reset_first=True, num_episodes=2), endpoint.state)
    assert wait(series)['phase'] == 'complete'
    assert events[-4:] == [('busy', True), ('busy', True), ('busy', False), packet['task_id']]
    assert events.count('reset-utm-left') == events.count(packet['task_id']) == 1


@pytest.mark.parametrize('rejected', [True, False])
def test_late_cleanup_only_retries_before_dispatch_and_preserves_save(tmp_path, rejected):
    from rebot_tasks.store import Conflict, PickupPreparationBusy
    events = []
    series, endpoint, packet = make_series(tmp_path, events)
    reset = packet['sequence'][1]['reset']['task_id']
    original = endpoint.start
    failed = []
    def prepare(name, *args, **kwargs):
        if name == reset and not failed:
            failed.append(name)
            if rejected:
                raise PickupPreparationBusy('still clearing')
            raise Conflict('unknown goal result')
        return original(name, *args, **kwargs)
    endpoint.start = prepare
    series.start(dict(packet, num_episodes=3), endpoint.state)
    state = wait(series)
    assert state['phase'] == ('complete' if rejected else 'failed')
    assert events.count(reset) == int(rejected)
    assert state['saved'] == (3 if rejected else 2)
    if not rejected:
        assert state['last_take'] == packet['task_id']
        assert state['error'] == 'unknown goal result'


def test_stop_during_status_handoff_does_not_dispatch(tmp_path):
    events = []
    series, endpoint, packet = make_series(tmp_path, events)
    def health():
        series.stop(series.status()['id'])
        return dict(connected=True, ready=False, busy=True)
    endpoint.health = health
    series.start(dict(packet, reset_first=True, num_episodes=2), endpoint.state)
    assert wait(series)['phase'] == 'stopped'
    assert packet['task_id'] not in events


def test_wrong_side_and_failed_reset_cannot_start_an_episode(tmp_path):
    events = []
    series, endpoint, packet = make_series(tmp_path,events)
    first,second=packet['sequence']
    with pytest.raises(ValueError,match='next task'):
        series.start(dict(packet,sequence=[dict(first,reset=second['reset'])]),endpoint.state)
    assert not events
    endpoint.rc = 'FAILED'
    series.start(dict(packet,reset_first=True),endpoint.state)
    assert wait(series)['phase']=='failed' and events==['reset-utm-left']


def test_stop_after_current_run_prevents_reset(tmp_path):
    events = []
    series, endpoint, packet = make_series(tmp_path,events)
    start=endpoint.start
    def stop(*args,**kwargs):
        series.stop(series.status()['id'])
        return start(*args,**kwargs)
    endpoint.start=stop
    series.start(packet,endpoint.state)
    assert wait(series)['phase']=='stopped' and len(events)==2


@pytest.mark.parametrize('side',['left','right'])
def test_reset_round_trips_editable_mtc_stages(side):
    t=task('reset-utm-'+side)
    _,pick,place=from_xml(to_xml(t))['root']['children']
    assert 'through_home_to' not in pick['params']
    assert pick['params']['mtc']['branches'][0]['stages'][-1]['target']=='home'
    assert place['params']['destination']=='printer_'+side
    assert place['params']['mtc']['placement_radius_mm']==30


def test_return_overlaps_export_and_next_warmup_overlaps_placement(tmp_path):
    events=[]
    series,endpoint,packet=make_series(tmp_path,events)
    second=packet['sequence'][1]
    # Exercise the same HOME-gated capture as the recording variants.
    saved=series.store.get(second['task_id'])
    saved['task']['root']['children'][1]['params']['mtc']['start_from_home']=True
    second['revision']=series.store.save(second['task_id'],saved['task'],saved['revision'])['revision']
    original=endpoint.start
    def run(name,*args,**kwargs):
        if name=='reset-utm-right':
            assert endpoint.state['state']=='finalizing'
            events.append(('reset during save',name))
            endpoint.state.update(state='idle')
            return dict(id=name,status='RUNNING',node_states={'place-on-bed':'RUNNING'})
        result=original(name,*args,**kwargs)
        if name==packet['task_id']:
            endpoint.state.update(state='finalizing',id=name)
        return result
    def finish(name):
        assert events[-1]==('arm',second['task_id'],None)
        events.append('reset complete')
        return dict(id=name,status='SUCCEEDED')
    arm=endpoint.recorder
    def recorder(request):
        if request['command']=='arm':
            endpoint.state.pop('id',None)
        return arm(request)
    series.recorder=recorder
    endpoint.start,endpoint.get=run,finish
    series.start(dict(packet,num_episodes=3),endpoint.state)
    assert wait(series)['phase']=='complete'
    assert events[-2:]==['reset complete',second['task_id']]


def test_camera_handoff_is_scoped_to_prepared_target_and_live_run(tmp_path):
    from rebot_tasks.auto_reset import printer_entry
    import copy
    series, endpoint, _ = make_series(tmp_path, [])
    saved = task('printer-scale-utm-right')
    root = copy.deepcopy(saved['root'])
    root['children'][1]['params']['mtc']['start_from_home'] = True
    view = printer_entry(root)
    assert view and view['side'] == 'right'
    assert view['frame'] == 'ax4lab_printer_right_fixed'
    assert not printer_entry(task('reset-utm-right')['root'])
    ident = saved['id']
    revision = series.store.get(ident)['revision']
    series.next_view = view
    series.next_arm = 'token'
    series.status(active=True, id='batch', phase='resetting', run_id='reset', task_id=ident,
                  revision=revision, preparing=True)
    endpoint.state.update(state='warming', arm_id='token', task_id=ident, revision=revision)
    assert series.handoff('a-different-reset') is None
    assert series.handoff('reset') == view
    assert series.handoff('reset',ready=True) is None
    endpoint.state.update(state='armed')
    assert series.handoff('reset',ready=True) == view
    series.stop('batch')
    assert series.handoff('reset',ready=True) is None


def test_stationary_feedback_settles_before_dispatch_and_stop_is_honored(tmp_path):
    events = []
    series, endpoint, packet = make_series(tmp_path, events)
    def interrupt(stopping):
        events.append('reconciling')
        stopping.set()
    endpoint.settle_idle_feedback = interrupt
    task = dict(task_id='a', revision=1, expected_calls=[])
    assert series._dispatch(task, 'resetting') is None
    assert events == ['reconciling']
