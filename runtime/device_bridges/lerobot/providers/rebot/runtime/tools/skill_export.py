#!/usr/bin/env python3
"""Review-approved physical takes -> LeRobot v3 + Isaac Lab Mimic demonstrations."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import sys
import tempfile
import xml.etree.ElementTree as ET

import h5py
import numpy as np
from scipy.spatial.transform import Rotation

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'src/rebot_vr_mock'))
from rebot_vr_mock.media_core import JOINT_NAMES
from rebot_vr_mock.media_record import create_dataset
from rebot_vr_mock.skill_record import load_images, save_json
from rebot_vr_mock.skill_segments import clip_segments, training_segments

ROBOT = ROOT.parent/'workcell/exports/isaac/robot.urdf'
ARMS = ('left','right')


def tcp_poses(joints, arm, model):
    """Batched forward kinematics using the same workcell transforms as Isaac."""
    link = arm + '_tcp'
    parents = {j.find('child').get('link'):j for j in model.findall('joint')}
    chain = []
    while link!='world':
        joint = parents[link]
        chain.append(joint)
        link = joint.find('parent').get('link')
    frames = np.repeat(np.eye(4)[None], len(joints), axis=0)
    for joint in reversed(chain):
        origin = joint.find('origin')
        if origin is not None:
            static = np.eye(4)
            static[:3,3] = np.fromstring(origin.get('xyz','0 0 0'),sep=' ')
            static[:3,:3] = Rotation.from_euler('xyz',np.fromstring(origin.get('rpy','0 0 0'),sep=' ')).as_matrix()
            frames = frames @ static
        if joint.get('type')!='fixed':
            axis = np.fromstring(joint.find('axis').get('xyz'),sep=' ')
            q = joints[:,JOINT_NAMES.index(joint.get('name'))]
            frames[:,:3,:3] = frames[:,:3,:3] @ Rotation.from_rotvec(q[:,None]*axis).as_matrix()
    return frames


def specimen_track(report, stamps, poses):
    # Use measured pickup and the stable support poses. While held, propagate
    # the last pose in the measured TCP frame. No object is invented on failure.
    initial = next((m for m in report['markers'] if m.get('specimen') and
                    m['phase'] in ('pregrasp','close')), None)
    if not initial:
        return None
    pose = np.asarray(initial['specimen'],dtype=float)
    result = np.repeat(pose[None],len(stamps),axis=0)
    arm = report['profile']['arm']
    if arm not in ARMS:
        return None
    ee = poses[arm]
    for event in report['markers']:
        i = int(np.searchsorted(stamps, event['time']))
        if i>=len(stamps):
            continue
        phase = event['phase']
        if phase in ('close','scale_attach','table_attach'):
            result[i:] = ee[i:] @ (np.linalg.inv(ee[i]) @ result[i])
        elif phase in ('scale_detach','table_detach','detach') and event.get('specimen'):
            result[i:] = np.asarray(event['specimen'])
        elif phase in ('release','tr_open','scale_open','table_open','utm_open'):
            result[i:] = result[i].copy()
    return result


def write_mimic(path, report, data, scene, window=slice(None)):
    model = ET.parse(ROBOT).getroot()
    stamps = data['observation.sample_time'].reshape(-1)
    states = data['observation.state']
    # A range may start with the part already held. Propagate all earlier
    # grasp/release events before selecting the same frames as LeRobot.
    ee = {side:tcp_poses(states,side,model) for side in ARMS}
    specimen = specimen_track(report,stamps,ee)
    if specimen is not None:
        specimen = specimen[window]
    states, stamps, actions = states[window], stamps[window], data['action'][window]
    n = len(actions)
    with h5py.File(path, 'w') as stream:
        group = stream.create_group('data')
        group.attrs['env_args'] = json.dumps(dict(env_name='AX4LAB-B601', type=2,
            env_kwargs={'revision':scene.get('revision'),'bed_revision':scene.get('bed_revision')}))
        group.attrs['total'] = n
        demo = group.create_group('demo_0')
        demo.attrs.update(num_samples=n, success=report['run_status']=='SUCCEEDED',
                          source_id=report['id'], estimated_object_pose=True, fps=report['fps'])
        demo.create_dataset('actions', data=actions)
        demo.create_dataset('obs/joint_pos', data=states)
        demo.create_dataset('obs/host_seconds', data=stamps)
        demo.create_dataset('initial_state/articulation/robot/joint_position', data=states[0])
        demo.attrs['joint_names'] = json.dumps(JOINT_NAMES)
        group = demo.create_group('obs/datagen_info')
        for side in ARMS:
            group.create_dataset('eef_pose/'+side, data=ee[side][window])
            group.create_dataset('target_eef_pose/'+side, data=tcp_poses(actions,side,model))
        for entity in scene.get('entities',[]):
            if entity['id'] in ('bench','printer_left','printer_right','utm','scale'):
                group.create_dataset('object_pose/'+entity['id'],data=np.repeat(
                    np.asarray(entity['world_transform'])[None],n,axis=0))
        for key,item in scene.get('surfaces',{}).items():
            if item.get('center_m') and key in ('table','scale_pan','utm_platen','printer_left','printer_right'):
                m = np.eye(4)
                m[:3,3] = item['center_m']
                group.create_dataset('object_pose/'+key+'_support', data=np.repeat(m[None],n,axis=0))
        if specimen is not None:
            group.create_dataset('object_pose/specimen',data=specimen)
            demo.create_dataset('initial_state/rigid_object/specimen/pose',data=specimen[0])
        if report.get('specimen_pose'):
            # Preserve the wrist observation independently of the trimmed demonstration.
            demo.attrs['specimen_pose'] = json.dumps(report['specimen_pose'], allow_nan=False)
        for i, row in enumerate(report['segments']):
            signal = group.create_dataset('subtask_term_signals/phase_%02d'%i,
                                          data=(np.arange(n)>=row['end']-1).astype(np.uint8))
            signal.attrs.update(skill=row['skill'],instruction=row['instruction'])
            signal.attrs['task'] = row.get('task', row['instruction'])
            if row.get('node_path'):
                signal.attrs.update(node_path=row['node_path'], timing=row.get('timing',''))
    return specimen is not None


def write_subtasks(root, segments, staging):
    """Annotate one finalized episode with the reviewed, clip-relative MTC segments."""
    from lerobot.annotations.steerable_pipeline import LanguageColumnsWriter
    from lerobot.annotations.steerable_pipeline.reader import iter_episodes
    from lerobot.annotations.steerable_pipeline.staging import EpisodeStaging
    from lerobot.datasets import language_feature_info, load_info, write_info

    # Use the stored frame timestamps, including a segment clipped at frame zero.
    # A subtask stays active until the next one. Node changes are not speech events.
    episode, = iter_episodes(root)
    EpisodeStaging(staging, episode.episode_index).write('plan', (
        dict(role='assistant', style='subtask', content=row['instruction'],
             timestamp=episode.frame_timestamps[row['start']])
        for row in segments
    ))
    LanguageColumnsWriter().write_all([episode], staging, root)
    info = load_info(root)
    info.features.update(language_feature_info())
    write_info(info, root)


def native_revision(source, target, start, end, segments):
    """Keep finalized media shared across labels, cuts and project snapshots."""
    import pandas as pd
    import pyarrow as pa
    import pyarrow.parquet as pq
    from lerobot.datasets.compute_stats import compute_episode_stats
    from lerobot.datasets.io_utils import write_tasks
    from skill_dataset import link_video

    shutil.copytree(source, target, copy_function=lambda src, dst:
                    link_video(src,dst) if str(src).endswith('.mp4') else shutil.copyfile(src,dst))
    meta = target/'meta'
    frame_path, = (target/'data').glob('*/*.parquet')
    frames = pq.read_table(frame_path)
    task_labels = pd.read_parquet(meta/'tasks.parquet').index.to_list()
    labels = [row['task'] for row in segments for _ in range(row['end']-row['start'])]
    if start == 0 and end == len(frames) and labels == [task_labels[i] for i in frames['task_index'].to_pylist()]:
        return
    # One native recording contains exactly one episode. LeRobot references
    # an interval of each video by from_timestamp, in the same way as a chunk.
    episode_path, = (meta/'episodes').glob('*/*.parquet')
    episodes = pq.read_table(episode_path)
    info = json.loads((meta/'info.json').read_text())
    stats = json.loads((meta/'stats.json').read_text())
    def replace(table, name, values):
        field = table.schema.field(name)
        return table.set_column(table.schema.get_field_index(name),field,pa.array(values,type=field.type))
    unique = list(dict.fromkeys(labels))
    write_tasks(pd.DataFrame({'task_index':range(len(unique))},index=pd.Index(unique,name='task')),target)
    info.update(total_tasks=len(unique),total_frames=end-start)
    episodes = replace(episodes,'tasks',[unique])
    length = end-start
    frames = frames.slice(start,length)
    changed = {'task_index':np.array([unique.index(label) for label in labels],dtype=np.int64)}
    if start or end!=stats['action']['count'][0]:
        changed.update(index=np.arange(length), frame_index=np.arange(length),
                       timestamp=np.arange(length,dtype=np.float32)/info['fps'])
        for key in ('length','dataset_to_index'):
            episodes = replace(episodes,key,[length])
        for key in episodes.column_names:
            if key.startswith('videos/') and key.endswith(('/from_timestamp','/to_timestamp')):
                offset = start if key.endswith('/from_timestamp') else end
                episodes = replace(episodes,key,[offset/info['fps']])
    for name, values in changed.items():
        frames = replace(frames,name,values)
    # Recompute scalar and trajectory statistics for the selected rows.
    numeric = {k:np.asarray(frames[k].to_pylist()) for k in frames.column_names}
    for name, values in compute_episode_stats(numeric,info['features']).items():
        stats[name] = {k:v.tolist() for k,v in values.items()}
        for k,value in stats[name].items():
            episodes = replace(episodes,f'stats/{name}/{k}',[value])
    pq.write_table(episodes,episode_path)
    pq.write_table(frames,frame_path)
    save_json(meta/'info.json',info)
    save_json(meta/'stats.json',stats)


def export(folder, output):
    report = json.loads((folder/'episode.json').read_text())
    if report['state'] != 'review' or report['run_status']!='SUCCEEDED':
        raise ValueError('Incomplete takes stay in the recording archive.')
    bounds, segments = training_segments(report)
    if report['metadata'].get('instruction_source') == 'grouped':
        report['node_segments'] = clip_segments(report['segments'], report['frames'], bounds)
    report.pop('groups', None)
    start, end = bounds['start'], bounds['end']
    # A route-gated take starts at HOME. Frame zero is its pre-motion view.
    index = max(0, report['pre_frames'] - 1)
    report.update(source_frames=report['frames'], source_pre_frames=report['pre_frames'],
                  training_range=bounds, frames=end-start, segments=segments,
                  pre_frames=max(0, min(end, report['pre_frames'])-start))
    scene = json.loads((folder/'scene.json').read_text())
    with np.load(folder/'trajectory.npz',allow_pickle=False) as f:
        data = dict(f)
    if output.exists():
        raise FileExistsError('This annotation revision was already exported.')
    output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as staging:
        dest = Path(staging)/'package'
        dest.mkdir()
        native = report.get('storage') == 'lerobot_v3'
        if native:
            native_revision(folder/'lerobot',dest/'lerobot',start,end,segments)
        else:
            # Older archived episodes can still be re-exported.
            dataset = create_dataset(report['cameras'],dest/'lerobot',report['fps'],streaming=True)
            try:
                for row in report['segments']:
                    for i in range(start + row['start'], start + row['end']):
                        frame = {k:v[i].copy() for k,v in data.items()}
                        frame.update(load_images(folder/'frames'/f'{i:07d}.npz', report['cameras']))
                        dataset.add_frame(dict(frame,task=row['task']))
                dataset.save_episode()
            finally:
                dataset.finalize()
        write_subtasks(dest/'lerobot', segments, Path(staging)/'annotations')
        # Keep a full resolution, aligned pre-motion still per camera alongside the videos.
        before = dest/'before'
        if native:
            shutil.copytree(folder/'before',before)
        else:
            before.mkdir()
            with np.load(folder/'frames'/f'{index:07d}.npz',allow_pickle=False) as images:
                for name in report['cameras']:
                    (before/(name+'.jpg')).write_bytes(images[name].tobytes())
                    (before/(name+'_depth.png')).write_bytes(images[name+'_depth'].tobytes())
        report['before_source_frame'] = index
        report['before_frame'] = index - start if start <= index < end else None
        report['before_depth_unit_m'] = .0001
        report['has_object_track'] = write_mimic(dest/'mimic.hdf5', report, data, scene, slice(start, end))
        if pose := report.get('specimen_pose'):
            # Dataset Manage moves this directory with the episode on merge and split.
            report['attempt_id'] = 'attempt_' + folder.name
            attempts = dest/'lerobot/sidecar/attempts'
            relative = Path('episode_000')/report['attempt_id']/'specimen_pose.json'
            (attempts/relative).parent.mkdir(parents=True)
            save_json(attempts/relative, dict(ok=True, pose=pose, source=pose['source'],
                      source_run_id=report['id'], specimen_id=report['metadata'].get('specimen_id')))
            event = dict(schema='atr.record_attempt.event.v1', event='specimen_pose_saved',
                         session_id=report['id'], timestamp=report['started_at'], episode_index=0,
                         attempt_id=report['attempt_id'], specimen_pose_path=str(relative))
            (attempts/'manifest.jsonl').write_text(json.dumps(event)+'\n')
        media = dest/'lerobot/meta/vr_media.json'
        description = json.loads(media.read_text())
        description.update(gripper_conversion=report['mapping'],capture_source='mtc_physical',
                           parent_run_id=report['id'],split=report['metadata']['split'])
        save_json(media,description)
        save_json(dest/'lerobot/meta/physical_skill.json', report)
        for file in ('run.json','scene.json'):
            shutil.copyfile(folder/file,dest/file)
        dest.rename(output)
    print(output,flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder',type=Path)
    parser.add_argument('output',type=Path)
    opts = parser.parse_args()
    export(opts.folder,opts.output)
