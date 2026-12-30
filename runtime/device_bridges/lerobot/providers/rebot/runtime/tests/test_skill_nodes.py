"""Passively label recorded node intervals, including repeated local IDs."""
from datetime import datetime, timezone
import json

import numpy as np
import pytest

from rebot_vr_mock.skill_segments import segment, validate


def stamp(t):
    return datetime.fromtimestamp(t, tz=timezone.utc).isoformat()


@pytest.mark.parametrize('axis', ['X', 'Y'])
@pytest.mark.parametrize('side', ['left', 'right'])
def test_record_after_pick_ready_and_keep_home_as_a_separate_prompt(axis, side):
    from rebot_vr_mock.skill_record import recording_start
    from rebot_vr_mock.skill_segments import recording_options, training_segments

    pick = worker(side)
    pick['params']['mtc'].update(grasp_profile='held_home', start_from_home=True)
    place = dict(id='place', type='MtcTransfer', params=dict(arm=side, mtc=dict(
        grasp_profile='weigh_transfer', table_regrasp={'axis': axis.lower()},
        branches=[dict(id='route', stages=[
            dict(id='via', target='table_home_transit', name='Carry via HOME'),
            dict(id='release', target='open', name='Release'),
            dict(id='last', target='home', name='HOMEPOSE')])])))
    run = dict(id='task-run', started_at=stamp(1), snapshot={'root':dict(type='Sequence', children=[pick, place])},
               events=[event(1, side), event(5, 'place')])
    config = dict(recording_options(run['snapshot']), instruction_source='task', instruction=axis+' PICK')
    mark = dict(arm=side, run_id=run['id'], node_id=side, phase='pick_ready', time=3.)
    events = [dict(mark, phase='capture', time=1.2), dict(mark, run_id='earlier', time=2.),
              dict(mark, node_id='other', time=2.5)]
    assert recording_start(run, config, events, 0) is None
    assert recording_start(run, {}, events, 0) == 0.
    events += [mark, dict(mark, phase='pregrasp', time=3.01),
               dict(mark, phase='table_home_transit', time=5.), dict(mark, phase='utm_open', time=6.),
               dict(mark, phase='home', time=7.)]
    start = recording_start(run, config, events, 0)
    assert start == 3.
    stamps = np.arange(start+.02, 8., .1)
    _, rows, _ = segment(run, stamps, None, events, 0, node_instructions={})
    report = dict(segments=rows, frames=len(stamps), metadata=config)
    _, labels = training_segments(report)
    assert labels[0]['node_path'] == side+'/path/move'
    assert [x['task'] for x in labels] == [axis+' PICK'] * 3 + ['HOMEPOSE']
    assert labels[-1]['node_path'] == 'place/route/last'
    assert labels[-1]['start'] == 40 and labels[-1]['end'] == len(stamps)
    report['training_range'] = dict(start=29, end=44)
    assert [x['task'] for x in training_segments(report)[1]] == [axis+' PICK',axis+' PICK','HOMEPOSE']


def event(t, name, status='RUNNING'):
    return dict(time=stamp(t), node_id=name, status=status)


def worker(side):
    stages = [dict(id='move', target='pregrasp', name='Approach'),
              dict(id='close', target='close', name='Close gripper'),
              dict(id='lift', target='lift', name='Lift')]
    return dict(id=side, type='MtcTransfer', label='Pick '+side,
                params=dict(arm=side, mtc=dict(branches=[dict(id='path', stages=stages)])))


def trace():
    return dict(started_at=stamp(1),snapshot=dict(root=dict(id='root',type='Sequence',
                children=[worker('left'),worker('right')])),
                events=[event(1,'root'), event(1,'left'),event(4,'left','SUCCESS'),
                        event(4,'right'), event(8,'right','SUCCESS')])


def test_two_arms_and_distinct_stage_instructions():
    run = trace()
    clocks = np.arange(240)/30
    markers = [dict(phase=phase,time=time,arm=arm) for time,phase,arm in [
        (1.5,'pregrasp','left'), (2,'close','left'), (2.1,'close','left'),
        (3,'lift','left'), (4.5,'close','left'), (5,'close','right'), (6,'lift','right')]]
    settings = {'right/path/close':'Secure the right specimen.'}
    _, labels, evidence = segment(run, clocks, np.zeros((240,14)), markers, 0, node_instructions=settings)
    assert [(r['start'],r.get('node_path')) for r in labels] == [
        (0,None), (30,'left'), (45,'left/path/move'), (60,'left/path/close'),
        (90,'left/path/lift'), (120,'right'), (150,'right/path/close'), (180,'right/path/lift')]
    assert labels[3]['instruction']=='Close gripper'
    assert labels[-2]['instruction']==settings['right/path/close']
    assert 'node_path' not in evidence[4]
    assert validate(labels,len(clocks))==labels


def test_repeat_uses_real_starts_and_ambiguous_paths_stay_at_owner():
    run = trace()
    run['events']=[event(1,'left'),event(2,'left','SUCCESS'),event(3,'left')]
    branches=run['snapshot']['root']['children'][0]['params']['mtc']['branches']
    branches.append(dict(branches[0],id='alternative'))
    markers=[dict(phase='close',time=1.5,arm='left')]
    _, rows, _=segment(run,np.arange(120)/30,np.zeros((120,14)),markers,0,node_instructions={})
    assert [(r['start'],r['skill']) for r in rows]==[(0,'before'),(30,'left'),(90,'left')]


def test_joined_targets_use_accepted_waypoints_without_extra_moves():
    run=trace()
    commands=np.zeros((240,14))
    commands[:,0]=np.arange(240)/30
    markers=[dict(phase='pregrasp',time=1.5,arm='left',joined=[
        ['pregrasp',{'left_joint1':2.5}], ['lift',{}]])]
    _,rows,_=segment(run,np.arange(240)/30,commands,markers,0,node_instructions={})
    assert rows[3]['start']==75 and rows[3]['node_path']=='left/path/lift'
    assert rows[3]['timing']=='accepted_waypoint'


def test_arm_only_configures_a_passive_capture(tmp_path,monkeypatch):
    import skill_station as station
    root=tmp_path/'tasks'
    root.mkdir()
    (root/'pick.json').write_text(json.dumps(dict(task=dict(name='Pick',root=worker('left')),revision=5)))
    recorder=station.Station(tmp_path,tmp_path/'takes','python')
    captured=[]
    monkeypatch.setattr(station,'capture',lambda root,console,config,*args:captured.append(config))
    monkeypatch.setattr(recorder,'background',lambda state,task_id,work:work())
    packet=dict(command='arm',revision=5,task_id='pick',cameras=['left_wrist'],pre_seconds=2,
                node_instructions={'left/path/close':'Secure the part.'})
    result=recorder.command(packet)
    assert result['cameras']==captured[0]['cameras']==['left_wrist']
    assert result['pre_seconds']==captured[0]['pre_seconds']==2
    assert captured[0]['node_instructions']==packet['node_instructions']
    with pytest.raises(ValueError,match='camera'):
        recorder.command(dict(packet,cameras=[]))
    assert len(captured)==1


@pytest.mark.parametrize('axis,arm', [('x','left'), ('y','right')])
def test_grouped_prompts_follow_the_observed_transfer_and_trim(axis, arm):
    from rebot_vr_mock.skill_segments import group_prompts, group_segments, training_segments
    from skill_station import PLAN
    pick = worker(arm)
    pick['params']['source'] = 'printer_' + arm
    pick['params']['mtc']['start_from_home'] = True
    route = dict(id='renamed',type='MtcTransfer',params=dict(destination='utm_platen',
                 mtc=dict(grasp_profile='weigh_transfer',table_regrasp=dict(axis=axis))))
    prompts = group_prompts(dict(root=dict(type='Sequence',children=[pick,route])), PLAN['instruction_presets'])
    events = [dict(phase=phase, time=t, run_id='current', arm=arm) for t,phase in [
        (-1,'home'), (1,'pregrasp'), (14,'scale_front'), (21,'weigh'), (22,'scale_regrasp'),
        (29,'base_transit'), (33,'home_transit'), (36,'table_open'), (43,'table_pregrasp'),
        (51,'table_home_transit'), (69,'utm_open'), (72,'retreat'), (74,'home')]]
    events.insert(2,dict(phase='home',time=3,run_id='prior',arm=arm))
    groups = group_segments(prompts, np.arange(80), events, 'current', arm)
    assert [row['instruction'] for row in groups] == ['PRINTER PICK','WEIGH','TABLE PLACE',axis.upper()+' PICK','HOMEPOSE']
    assert [row['start'] for row in groups] == [0,14,29,43,72]
    report = dict(frames=80, metadata=dict(instruction_source='grouped'), groups=groups,
                  training_range=dict(start=17, end=70), segments=[])
    _, clipped = training_segments(report)
    assert [(r['start'],r['end'],r['task']) for r in clipped] == [
        (0,12,'WEIGH'),(12,26,'TABLE PLACE'),(26,53,axis.upper()+' PICK')]
    assert groups[0]['start'] == 0 and groups[-1]['end'] == 80


def test_folder_progress_retry_and_undo_are_independent_of_exports(tmp_path,monkeypatch):
    from skill_station import Station
    s = Station(tmp_path,tmp_path/'takes','python')
    (tmp_path/'tasks').mkdir()
    (tmp_path/'task-projects.json').write_text(json.dumps({'assignments':{'left':'a','right':'a','other':'b'}}))
    def take(key,task,success=True,previous=None):
        folder=s.root/(key*32)
        folder.mkdir()
        data=dict(id=folder.name,revision=1,task_id=task,started_at=key,state='review' if success else 'incomplete',
                  metadata={'num_episodes':10, **(previous or {})},label_revision=0,segments=[])
        (folder/'episode.json').write_text(json.dumps(data))
        return data['id']
    first=take('1','left')
    take('2','right')
    take('3','other')
    (tmp_path/'tasks/left.json').write_text(json.dumps(dict(task=dict(name='Pick',root=worker('left')),revision=1)))
    packet=dict(command='arm',action='retry',id=first,task_id='left',revision=1,num_episodes=10)
    pending=[]
    monkeypatch.setattr(s,'background',lambda *args:pending.append(args[-1]))
    monkeypatch.setattr('skill_station.capture',lambda root,console,config,*args:configs.append(config))
    configs=[]
    s.command(packet)
    pending.pop()()
    take('4','left',False,configs[0])
    assert s.status()['projects']['a']['saved']==2 and first in {t['id'] for t in s.status()['takes']}
    replacement=take('5','left',True,configs[0])
    status=s.status()
    assert status['projects']['a']['saved']==2 and status['projects']['b']['saved']==1
    assert first not in {t['id'] for t in status['takes']}
    assert status['takes'][0]['episode_number']==1
    for _ in range(2):
        assert s.command(dict(command='archive',id=replacement))['projects']['a']['saved']==1
    assert s.command(dict(command='restore',id=replacement))['projects']['a']['saved']==2
    assert Station(tmp_path,s.root,'python').status()['projects']['a']['saved']==2


@pytest.mark.parametrize('arm', ['left', 'right'])
def test_direct_z_recording_does_not_invent_table_contact(arm):
    from rebot_vr_mock.skill_segments import group_prompts, group_segments, recording_options, profile
    from skill_station import PLAN
    from pathlib import Path
    task = json.loads((Path(__file__).parents[1] / 'console/examples' / f'record-utm-z-{arm}.json').read_text())
    assert recording_options(task)['start_from_home']
    assert profile(task)['axis'] == 'z'
    prompts = group_prompts(task, PLAN['instruction_presets'])
    assert list(prompts.values()) == ['PRINTER PICK','WEIGH','Z PICK','HOMEPOSE']
    events = [dict(phase=p, time=t, run_id='now', arm=arm) for t, p in [
        (2,'grasp'), (10,'scale_front'), (20,'weigh'), (27,'scale_regrasp'), (30,'scale_close'),
        (36,'base_transit'), (42,'home_transit'), (53,'place'), (58,'retreat'), (65,'home')]]
    cuts = group_segments(prompts, np.arange(70), events, 'now', arm)
    assert [(s['instruction'],s['start'],s['end']) for s in cuts] == [
        ('PRINTER PICK',0,10), ('WEIGH',10,27), ('Z PICK',27,58), ('HOMEPOSE',58,70)]
