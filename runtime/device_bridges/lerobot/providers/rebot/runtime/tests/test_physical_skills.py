"""Test recorder semantics without sending commands, acquiring devices or creating training runs."""
import json
import socket
from types import SimpleNamespace as NS

import numpy as np
import pytest

from rebot_vr_mock.skill_camera import FrameSlot
from rebot_vr_mock.skill_segments import match, segment, validate, training_segments


def test_disconnected_camera_at_end_is_distinct_from_one_late_frame():
    from collections import Counter
    from rebot_vr_mock.skill_record import Take
    take = NS(cameras=('front','left_wrist'), drops=Counter(), interrupted_cameras=set(), start=9.)
    previous = {'front':NS(time=11.), 'left_wrist':NS(time=10.)}
    Take.miss(take, 'stale', 10.2, previous)
    assert not take.interrupted_cameras
    Take.miss(take, 'stale', 11.1, previous)
    assert take.interrupted_cameras=={'left_wrist'} and take.drops['stale']==2


@pytest.mark.parametrize('side', ['left', 'right'])
def test_first_d405_box_survives_regrasp_and_excludes_overhead(tmp_path, side):
    from rebot_vr_mock.grasp_geometry import CAMERA_SERIALS
    from rebot_vr_mock.skill_specimen import initial_specimen

    run = dict(started_at='1970-01-01T00:00:01+00:00', finished_at='1970-01-01T00:00:07+00:00')
    markers = [dict(folder='pick', phase='capture'), dict(folder='pick', phase='close')]
    case = tmp_path/'pick'

    def capture(name, timestamp, serial):
        directory = case/name
        directory.mkdir(parents=True)
        (directory/'metadata.json').write_text(json.dumps(dict(side=side, time=timestamp, serial=serial)))

    def box(t, x):
        matrix = np.eye(4)
        matrix[:3, 3] = [x, -.125, .25]
        return json.dumps(dict(event='SPECIMEN_COLLISION', timestamp=t, world_box=matrix.tolist()))

    capture('previous', .8, CAMERA_SERIALS[side])
    capture('overhead', 1.5, '262522301213')
    (case/'events.jsonl').write_text('\n'.join([box(1.2, .1), box(2., .2), box(4., .5), box(6., .8)]))
    assert initial_specimen(tmp_path, markers, run) is None
    capture('wrist', 3., CAMERA_SERIALS[side])
    capture('regrasp', 5., CAMERA_SERIALS[side])
    assert initial_specimen(tmp_path, [], run) is None
    pose = initial_specimen(tmp_path, markers, run)['pose']
    assert pose['source'] == 'd405_pick_box' and pose['camera_serial'] == CAMERA_SERIALS[side]
    assert pose['observed_at'] == 3. and pose['arm'] == side
    assert pose['position_isaac_world_mm'] == dict(x=500., y=-125., z=250.)
    assert pose['orientation_xyzw'] == [0., 0., 0., 1.]


@pytest.mark.parametrize('prompt', ['X PICK', 'Y PICK', 'Carry the sample to the tray.'])
def test_training_range_preserves_source_and_uses_one_task_across_nodes(prompt):
    labels = [dict(start=0, end=15, skill='first', instruction='Grasp.', node_path='pick/a'),
              dict(start=15, end=21, skill='next', instruction='Lift.', node_path='pick/b'),
              dict(start=21, end=30, skill='home', instruction='Return.')]
    report = dict(frames=30, segments=labels, metadata=dict(instruction=prompt, instruction_source='task'),
                  training_range=dict(start=7, end=20))
    original = json.dumps(report)
    _, rows = training_segments(report)
    assert [(r['start'], r['end'], r['task']) for r in rows] == [(0,8,prompt), (8,13,prompt)]
    assert [(r['instruction'],r['node_path']) for r in rows] == [('Grasp.','pick/a'), ('Lift.','pick/b')]
    assert json.dumps(report) == original
    # Old recordings have no training overrides.
    bounds, rows = training_segments(dict(frames=30, segments=labels, metadata={}))
    assert bounds == dict(start=0, end=30)
    assert [r['task'] for r in rows] == ['Grasp.', 'Lift.', 'Return.']


@pytest.mark.parametrize('mode', ['task', 'segment'])
def test_native_subtasks_follow_reviewed_boundaries_without_replacing_task(tmp_path, mode):
    pytest.importorskip('lerobot')  # Export runs in the LeRobot environment, outside ROS.
    from lerobot.datasets.language_render import active_at
    from lerobot.datasets.lerobot_dataset import LeRobotDataset
    from lerobot.utils.collate import lerobot_collate_fn
    from skill_export import write_subtasks

    report = dict(frames=10, training_range=dict(start=2, end=9),
                  metadata=dict(instruction='Transfer sample', instruction_source=mode),
                  segments=[
                      dict(start=0, end=4, skill='prepare', instruction='Prepare.', node_path='a'),
                      dict(start=4, end=6, skill='move', instruction='Approach.', node_path='b'),
                      dict(start=6, end=9, skill='close', instruction='Grasp.', node_path='c'),
                      dict(start=9, end=10, skill='exit', instruction='Leave.', node_path='d')])
    _, segments = training_segments(report)
    root = tmp_path/'dataset'
    dataset = LeRobotDataset.create('local/test', fps=30, root=root, use_videos=False,
                                    features={'action': dict(dtype='float32', shape=(1,), names=['joint'])})
    for row in segments:
        for frame in range(row['start'], row['end']):
            dataset.add_frame(dict(action=np.array([frame], dtype=np.float32), task=row['task']))
    dataset.save_episode()
    dataset.finalize()
    write_subtasks(root, segments, tmp_path/'staging')

    ds = LeRobotDataset('local/test', root=root)
    assert ds.meta.has_language_columns and len(ds) == 7
    batch = lerobot_collate_fn([ds[i] for i in range(len(ds))])
    expected = ['Prepare.'] * 2 + ['Approach.'] * 2 + ['Grasp.'] * 3
    assert batch['task'] == (['Transfer sample'] * 7 if mode == 'task' else expected)
    assert batch['language_events'] == [[] for _ in expected]
    for i, rows in enumerate(batch['language_persistent']):
        assert len(rows) == 3 and rows == batch['language_persistent'][0]
        assert active_at(float(batch['timestamp'][i]), persistent=rows, style='subtask')['content'] == expected[i]


def test_relabel_existing_take_without_recutting_or_changing_previous_export(tmp_path):
    from skill_station import Station
    station = Station(tmp_path, tmp_path/'takes', 'python')
    folder = station.root / ('a'*32)
    (folder/'r1/lerobot/meta').mkdir(parents=True)
    (folder/'r1/lerobot/meta/info.json').write_text('{}')
    row = dict(start=0, end=10, skill='move', instruction='Move.')
    path = folder/'episode.json'
    path.write_text(json.dumps(dict(id=folder.name, frames=10, state='review', label_revision=1,
                                    metadata=dict(instruction='Demo'), segments=[row])))
    packet = dict(command='label', id=folder.name, label_revision=1, instruction='Transfer',
                  instruction_source='task', training_range={'start':2,'end':8})
    with pytest.raises(ValueError, match='frame range'):
        station.command(dict(packet, training_range={'start':0,'end':11}))
    saved = station.command(packet)
    assert saved['metadata']['instruction_source'] == 'task' and saved['training_frames'] == 6
    assert saved['segments'] == [row] and saved['frames'] == 10
    assert saved['label_revision'] == 2 and 'package' not in saved
    assert (folder/'r1/lerobot/meta/info.json').read_text() == '{}'
    assert station.command(dict(command='detail', id=folder.name)) == saved


def test_project_dataset_includes_all_episodes_across_tasks_and_keeps_splits_separate(tmp_path):
    from skill_station import Station
    station = Station(tmp_path,tmp_path/'takes','python')
    def add(i, project='a', split='train', rev=1, **fields):
        folder = station.root / f'{i:032x}'
        (folder/f'r{rev}/lerobot/meta').mkdir(parents=True)
        (folder/f'r{rev}/lerobot/meta/info.json').write_text('{}')
        (folder/'episode.json').write_text(json.dumps(dict(
            id=folder.name,task_id=['left','right'][i%2],started_at=f'{i:03}',state='review',
            label_revision=rev,frames=10,metadata=dict(project_id=project,split=split,**fields))))
        return folder.name
    ids = [add(i) for i in range(83)]
    add(83,split='holdout')
    add(84,project='b')
    add(85,cameras=['front'])
    changed = add(86,retry_of=ids[1],episode_order='001')
    assert len(station.status()['takes'])<=80
    sets=station.catalog()[2]
    assert len(sets)==4
    current=max(sets,key=lambda s:s['total_episodes'])
    assert current['sources'][1]==[changed,1]
    assert current['total_episodes']==83 and current['total_frames']==830
    assert current['split']=='train' and current['project_id']=='a'
    assert not current['ready']
    add(0,rev=2)
    updated=max(station.catalog()[2],key=lambda s:s['total_episodes'])
    assert current['repo_id']==updated['repo_id'] and current['path']!=updated['path']


def demo(source='printer_left', arm='left', axis=None):
    mtc = {'table_regrasp':{'axis':axis}} if axis else {}
    parts = [dict(type='MtcTransfer', params=dict(source=source,arm=side,mtc=mtc))
             for side in (['left','right'] if arm=='auto' else [arm])]
    return dict(started_at='1970-01-01T00:00:01+00:00',snapshot={'root':dict(type='Sequence',children=parts)})


def test_contacts_are_action_boundaries():
    state = [(1.00,'before'),(1.03,'future')]
    actions = [(.99,'old'),(1.025,'next'),(1.03,'late')]
    assert match(1.01,state,actions,1/30)==(state[0],actions[1])
    with pytest.raises(ValueError):
        match(1.01,state,actions[:1],1/30)


@pytest.mark.parametrize('arm', ['left','right'])
def test_retrieval_tracks_selected_branch_and_native_release(arm):
    ts=np.arange(300)/30
    commands=np.zeros((len(ts),14))
    col=6 if arm=='left' else 13
    commands[:105,col]=.05
    commands[105:215,col]=.023
    commands[215:,col]=.05
    events=[dict(time=t,phase=p,arm=arm) for t,p in [(2,'pregrasp'),(3.5,'close'),(4,'lift'),(6,'held_pose')]]
    info,labels,marks=segment(demo('utm_platen','auto'),ts,commands,events,0)
    assert info['arm']==arm and info['family']=='utm_removal'
    assert [r['skill'] for r in labels]==['before','observe','remove','withdraw','discard','home']
    assert labels[-2]['start']==215
    assert marks[-1]['phase']=='tr_open'
    assert validate(labels,len(ts))==labels


@pytest.mark.parametrize('axis',[None,'x','y'])
def test_journey_through_scale_and_optional_table(axis):
    ts=np.arange(500)/30
    commands=np.zeros((len(ts),14))
    commands[:,0]=ts
    stages=[(2,'pregrasp'),(3,'close'),(4,'scale_front'),(6,'weigh'),(7,'scale_close')]
    if axis:
        stages.extend([(8,'table_carry'),(9,'table_pregrasp')])
    stages.extend([(10,'carry'),(12,'retreat')])
    events=[dict(time=t,phase=p,arm='left') for t,p in stages]
    events.insert(0,dict(time=.9,arm='right',phase='close'))
    events[3]['joined']=[['scale_front',{'left_joint1':5.1}],['scale_place',{}]]
    info,labels,marks=segment(demo(axis=axis),ts,commands,events,0)
    assert info['axis']==(axis or 'z')
    assert [r['skill'] for r in labels]==['before','observe','pick','scale','weigh','regrasp']+(
        ['table','turn'] if axis else [])+['utm','home']
    assert next(m for m in marks if m['phase']=='scale_place')['time']==5.1
    assert validate(labels,len(ts))==labels
    labels[0]['end']-=1
    with pytest.raises(ValueError):
        validate(labels,len(ts))


def test_late_publication_uses_the_rgbd_pair_captured_before_the_tick():
    from rebot_vr_mock.skill_record import select_exposures
    old, late, future = (NS(time=t) for t in (.960, .994, 1.029))
    streams = {'front': [old, late, future], 'left_wrist': [future]}
    assert select_exposures(streams, 1., {}) == {'front': late}
    assert select_exposures(streams, 1., {'front': old.time}) == {'front': late}
    # No extrapolation when a camera genuinely stalls.
    assert select_exposures(streams, 2., {'front': future.time})['front'] is future


def test_camera_burst_cannot_remove_a_pending_ticks_frame():
    from rebot_vr_mock.skill_record import select_exposures
    before = NS(time=.993)
    future = [NS(time=1.+i*.01) for i in range(1, 9)]
    streams = {'front': future[-6:]}
    assert select_exposures(streams, 1., {}, {'front':before})['front'] is before
    assert not select_exposures(streams, 1., {}, {'front':future[0]})


def test_same_rate_clock_jitter_keeps_adjacent_exposures_without_reordering():
    from rebot_vr_mock.skill_record import select_exposures
    stream = [NS(time=i/30 + (-.001 if i % 2 else .001)) for i in range(30)]
    used, selected = {}, []
    for i in range(1, 29):
        tick = i/30
        frame = select_exposures({'front':stream[max(i-2,0):i+4]}, tick, used)['front']
        assert 0 <= tick-frame.time <= 1.25/30
        used['front'] = frame.time
        selected.append(frame.time)
    assert np.all(np.diff(selected) > 0)
    assert select_exposures({'front':stream}, stream[-1].time+.02, {'front':0.})['front'] is stream[-1]


def test_camera_slot_has_one_latest_copy(tmp_path):
    writer=FrameSlot(tmp_path/'frame')
    reader=FrameSlot(tmp_path/'frame')
    try:
        for i in (1,2):
            writer.put(i,np.full((3,5,3),i,np.uint8),np.full((3,5),i,np.uint16),.001)
        sample=reader.read(0)
        assert np.all(sample.rgb==2) and np.allclose(sample.depth,.002)
        assert reader.read(sample.time) is None
    finally:
        reader.close()
        writer.close()


@pytest.mark.parametrize('status,expected',[('SUCCEEDED','review'),('CANCELED','incomplete')])
def test_take_preserves_source_and_before_frame(tmp_path,status,expected,monkeypatch):
    from rebot_vr_mock import skill_record as rec
    monkeypatch.setattr(rec,'mapping_metadata',lambda:{})
    run=dict(demo('utm_platen'),id='a'*32,task_id='retrieve',revision=2,status=status,
             xml_sha256='abc',plan_only=False,measurements={})
    cams={'front':{}}
    take=rec.Take(tmp_path,run,dict(split='holdout'),cams,{'revision':4},0)
    for when in (.97,1.,1.033):
        take.submit({'observation.sample_time':np.array([when]),
                     'observation.source_time':np.repeat(when,3),
                     'observation.images.front':np.full((8,8,3),12,np.uint8),
                     'observation.depth.front':np.full((8,8,1),.3,np.float32),
                     'observation.state':np.zeros(14),'action':np.ones(14)})
    report=take.finish(run)
    assert report['state']==expected and report['pre_frames']==1
    assert report['scene_revision']==4 and report['target']=='physical'
    assert report['metadata']['split']=='holdout'
    data=dict(rec.load_images(take.folder/'frames/0000000.npz',cams))
    assert np.allclose(data['observation.depth.front'],.3)
    with np.load(take.folder/'trajectory.npz') as raw:
        assert not np.any(raw['observation.state']) and np.all(raw['action'])



def test_labels_are_best_effort(tmp_path,monkeypatch):
    import skill_markers as markers
    monkeypatch.setattr(markers,'BUS',tmp_path)
    node=NS(side='left',specimen_world=np.eye(4))
    markers.mark(node,'CLOSE')
    (tmp_path/'capture').touch()
    markers.mark(node,'unknown',placement={},support='missing')
    with socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM) as peer:
        peer.bind(str(tmp_path/'markers'))
        peer.settimeout(.3)
        markers.mark(node,'CLOSE')
        assert json.loads(peer.recv(10000))['specimen']==np.eye(4).tolist()
