#!/usr/bin/env python3
"""Local passive B601 recorder. No BT goal, trajectory, motor or camera control."""
import argparse
import base64
from contextlib import contextmanager, nullcontext
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import socket
import socketserver
import subprocess
import sys
import threading
import time
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'src/rebot_vr_mock'), str(ROOT/'console'), str(ROOT/'integrations/ax4lab')]

from rebot_tasks.skill_api import SOCKET, MAX, send_reply, socket_path
from rebot_tasks.model import valid_id
from skill_dataset import collections
from rebot_vr_mock.skill_camera import BUS, FrameSlot
from rebot_vr_mock.skill_record import Signals, record, save_json, thumbnail, preview_url
from rebot_vr_mock.skill_segments import (
    group_prompts, instruction_source, profile, recording_options, training_range, validate,
)

PLAN = json.loads((ROOT/'docs/motion-episode-seeds.json').read_text())
CAMERAS = json.loads((ROOT/'config/media.json').read_text())['cameras']


@contextmanager
def telemetry_reader():
    """Keep ROS discovery out of loaded motion, with bounded feedback history."""
    from media_observer import Observer
    import rclpy
    signals = Signals()

    class Passive(Observer):
        def send(self, data):
            signals.receive(data)

    node = Passive(None)
    executor = rclpy.executors.SingleThreadedExecutor()
    executor.add_node(node)
    reader = threading.Thread(target=executor.spin,daemon=True)
    reader.start()
    try:
        yield signals
    finally:
        executor.shutdown()
        reader.join(2)
        node.sock.close()
        node.destroy_node()


def capture(root, console, config, stop, update, python=None, reader=None):
    from isaac_workcell import read_scene
    from skill_calibration import camera_geometry
    with (nullcontext(reader) if reader is not None else telemetry_reader()) as signals:
        try:
            scene = read_scene()
        except (OSError, ValueError) as exc:
            scene = {'unavailable':str(exc)}
        grasp_root = ROOT/'.runtime/grasp-search'
        tracking = grasp_root/'tracking-surfaces.json'
        try:
            scene['camera_geometry'] = camera_geometry(grasp_root, CAMERAS)
            if tracking.exists():
                scene['surfaces'] = json.loads(tracking.read_text()).get('surfaces',{})
        except (OSError, ValueError, KeyError) as exc:
            scene['calibration_warning'] = str(exc)
        selected = {name: CAMERAS[name] for name in config['cameras']}
        from contextlib import closing
        from skill_stream import NativeWriter
        from rebot_vr_mock.skill_record import FPS
        with closing(NativeWriter(python or sys.executable, root, selected, FPS)) as writer:
            return record(signals, root, console, config, selected, scene, stop, update,
                          grasp_root=grasp_root, writer=writer)


class Station:
    def __init__(self, console, root, python, reader=None):
        self.reader = reader
        self.console, self.root, self.python = console, root, python
        self.stop = threading.Event()
        self.lock = threading.RLock()
        self.live = {'state':'idle'}
        self.root.mkdir(mode=0o700, parents=True,exist_ok=True)

    def update(self, **fields):
        with self.lock:
            self.live.update(fields)

    def background(self, state, task_id, work):
        if self.live['state']!='idle':
            raise ValueError('The recorder is busy.')
        self.stop.clear()
        self.live = dict(state=state, task_id=task_id, message='')
        def run():
            message = ''
            try:
                work()
            except Exception as exc:
                traceback.print_exc()
                message = str(exc)[:480]
            finally:
                with self.lock:
                    self.live = dict(state='idle',message=message)
        threading.Thread(target=run,daemon=True).start()

    def describe(self, episode):
        folder = self.root/episode['id']
        package = folder/('r%d'%episode['label_revision'])
        data = {k:episode.get(k) for k in ('id','task_id','started_at','revision','state','frames','pre_frames',
            'fps','max_gap_s','dropped','metadata','label_revision','profile','error','run_status')}
        # Status contains up to 80 takes. Keep the full instruction map on disk.
        data['metadata'] = {k:v for k,v in (data['metadata'] or {}).items()
                            if k not in ('node_instructions', 'group_instructions')}
        if episode.get('specimen_pose'):
            data['specimen_pose'] = episode['specimen_pose']
        if bounds := episode.get('training_range'):
            data['training_range'] = bounds
            data['training_frames'] = bounds['end'] - bounds['start']
        if (package/'lerobot/meta/info.json').exists():
            data['package'] = str(package)
            if data['metadata'].get('instruction_source') == 'grouped':
                bounds = episode.get('training_range') or {'start': 0, 'end': episode['frames']}
                data['training_instructions'] = list(dict.fromkeys(
                    row['instruction'] for row in episode['groups']
                    if row['end'] > bounds['start'] and row['start'] < bounds['end']))
        return data

    def detail(self, entry):
        data = self.describe(entry)
        data.update(segments=entry['segments'], node_instructions=entry['metadata'].get('node_instructions', {}))
        if entry.get('groups'):
            data['groups'] = entry['groups']
            data['metadata']['group_instructions'] = entry['metadata'].get('group_instructions', {})
        return data

    def projects(self):
        path = self.console/'task-projects.json'
        return json.loads(path.read_text()) if path.exists() else {}

    def assignments(self):
        return self.projects().get('assignments',{})

    def catalog(self, exporting=None):
        # Count finished runs, never clicks, annotation revisions or export folders.
        # Snapshot the folder at arming so moving a task cannot move recorded data.
        projects = self.projects()
        assignments = projects.get('assignments',{})
        names = {p['id']:p['name'] for p in projects.get('folders',[])}
        names['unfiled'] = 'Unfiled'
        takes, replaced, progress = [], set(), {}
        for path in self.root.glob('*/episode.json'):
            take = json.loads(path.read_text())
            if take['state']=='recording':
                if self.live.get('id')==take['id']:
                    continue
                take.update(state='incomplete',error='Recording interrupted')
            meta = take['metadata']
            key = meta.get('project_id', assignments.get(take.get('task_id'), 'unfiled'))
            stats = progress.setdefault(key, dict(saved=0))
            if take['state']=='review' and meta.get('retry_of'):
                replaced.add(meta['retry_of'])
            if take.get('archived_at'):
                if stats.get('archived_at', 0) < take['archived_at']:
                    stats.update(archived_at=take['archived_at'], archived_id=take['id'])
                continue
            summary = self.describe(take)
            summary['project_id'] = key
            if isinstance(take.get('cameras'),dict):
                summary['camera_shapes'] = {k:[v['width'],v['height']] for k,v in take['cameras'].items()}
            takes.append(summary)
        takes = [t for t in takes if t['id'] not in replaced]
        for t in sorted(takes, key=lambda t:(t['metadata'].get('episode_order') or t['started_at'] or '',t['id'])):
            stats = progress[t['project_id']]
            if t['state']=='review':
                stats['saved'] += 1
                t['episode_number'] = stats['saved']
        takes.sort(key=lambda t:t['started_at'] or '', reverse=True)
        for t in takes:
            if t['metadata'].get('num_episodes'):
                progress[t['project_id']].setdefault('num_episodes', t['metadata']['num_episodes'])
        datasets = collections(self.root,takes,names,exporting)
        for t in takes:
            t.pop('camera_shapes',None)
        return takes,progress,datasets

    def status(self, *, collection_poll=False):
        takes,progress,datasets = self.catalog()
        for item in datasets:
            item.pop('sources')
        response = dict(self.live, takes=[], projects=progress, datasets=datasets, slots=PLAN['slots'], root=str(self.root),
                        auto_export=True, instruction_presets=PLAN.get('instruction_presets', []))
        remaining = MAX - len(json.dumps(response, ensure_ascii=False).encode())
        # The collector needs just the current handoff and its predecessor.
        # Counts and readiness are still computed from the full catalogue.
        for take in takes[:2 if collection_poll else 80]:
            remaining -= len(json.dumps(take, ensure_ascii=False).encode()) + 2
            if remaining < 0:
                break
            response['takes'].append(take)
        return response

    def export(self, folder, revision):
        _,_,datasets = self.catalog(exporting=folder.name)
        groups = [g for g in datasets if not g['ready'] and [folder.name,revision] in g['sources']]
        self.publish(folder,groups,[folder.name,revision])

    def publish(self, folder, groups, export=None):
        command = [self.python, ROOT/'tools/skill_dataset.py']
        job = dict(root=str(self.root), export=export, datasets=groups)
        log = folder/'export.log'
        env = {k:v for k,v in os.environ.items() if k not in ('PYTHONPATH','LD_LIBRARY_PATH','PYTHONHOME')}
        env.update(PYTHONPATH=str(ROOT.parents[4]), HF_HUB_OFFLINE='1', HF_DATASETS_OFFLINE='1')
        with log.open('w') as stream:
            code = subprocess.run(command, input=json.dumps(job).encode(), stdout=stream,
                                  stderr=subprocess.STDOUT, env=env, cwd=ROOT).returncode
        if code:
            raise RuntimeError(f'Export failed. {log.read_text(errors="replace")[-300:]}')

    def sync_datasets(self):
        _,_,datasets = self.catalog()
        groups = [g for g in datasets if not g['ready']]
        if groups:
            self.background('exporting','',lambda:self.publish(self.root,groups))
            self.live['message'] = 'Updating project datasets.'

    def collect(self, config):
        ident = capture(self.root, self.console, config, self.stop, self.update, self.python, self.reader)
        if not ident or not config.get('auto_export'):
            return
        folder = self.root/ident
        path = folder/'episode.json'
        entry = json.loads(path.read_text())
        if entry['state'] != 'review':
            return
        self.update(state='exporting', message='Adding the episode to the project dataset.')
        entry['label_revision'] = 1
        save_json(path, entry)
        self.export(folder, 1)

    def arm(self, packet):
        task_id = valid_id(packet.get('task_id'))
        saved = json.loads((self.console/'tasks'/(task_id+'.json')).read_text())
        if saved['revision']!=packet.get('revision'):
            raise ValueError('Saved task revision changed.')
        info = profile(saved['task'])
        config = dict(task_id=task_id, revision=saved['revision'], split=packet.get('split','train'))
        config.update(recording_options(saved['task']))
        config['project_id'] = self.assignments().get(task_id, 'unfiled')
        if 'num_episodes' in packet:
            goal = packet['num_episodes']
            if type(goal) is not int or goal < 1:
                raise ValueError('Choose a positive episode count.')
            config['num_episodes'] = goal
        if packet.get('action') == 'retry':
            # Keep the previous take until its replacement actually succeeds.
            previous = next((row for row in self.status()['takes'] if row['id']==packet.get('id')), None)
            if not previous or (previous['task_id'], previous['revision'], previous['project_id']) != (
                    task_id, saved['revision'], config['project_id']):
                raise ValueError('Select the recorded task and revision to retry this episode.')
            original = previous['metadata'].get('retry_of') if previous['state'] != 'review' else None
            config.update(retry_of=original or previous['id'], episode_order=previous['metadata'].get('episode_order')
                          or previous['started_at'])
        if config['split'] not in ('train','holdout'):
            raise ValueError('Choose train or holdout.')
        for key in ('specimen_id','print_id','instruction'):
            value = packet.get(key,'')
            if not isinstance(value,str) or len(value)>512:
                raise ValueError('Expected a short '+key)
            config[key] = value.strip()
        if packet.get('seed_id'):
            slot = next((s for s in PLAN['slots'] if s['seed_id']==packet['seed_id'] and s['task_id']==task_id), None)
            if not slot:
                raise ValueError('Choose a matching slot for this task.')
            config.update(seed_id=slot['seed_id'],split=slot['split'])
        from_home = config.get('start_from_home', False)
        groups = group_prompts(saved['task'], PLAN['instruction_presets'])
        if not config['instruction']:
            axis = info['axis']
            config['instruction'] = groups.get('axis_pick') or (
                f'{axis.upper()} PICK' if from_home and axis in ('x', 'y') else saved['task']['name'])
        default = 'grouped' if groups else 'task' if from_home else 'segment'
        config['instruction_source'] = instruction_source(packet.get('instruction_source', default))
        if groups:
            groups['axis_pick'] = config['instruction']
            overrides = packet.get('group_instructions', {})
            # A mixed series carries the shared instructions from the first
            # recording. The direct transfer has no table operation.
            if 'table_place' not in groups and isinstance(overrides, dict):
                overrides = {k:v for k,v in overrides.items() if k != 'table_place'}
            if not isinstance(overrides, dict) or any(
                    k not in groups or not isinstance(v, str) or not v.strip() or len(v) > 512
                    for k, v in overrides.items()):
                raise ValueError('Enter a short instruction for each skill.')
            groups.update({k: v.strip() for k, v in overrides.items()})
            config['group_instructions'] = groups
            if config['instruction_source'] == 'grouped':
                config['instruction'] = groups['axis_pick']
        elif config['instruction_source'] == 'grouped':
            raise ValueError('Grouped recording requires a HOME departure and a printer-to-UTM weighing route.')
        cameras = packet.get('cameras', list(CAMERAS))
        if not isinstance(cameras, list) or not cameras or not all(isinstance(c, str) and c in CAMERAS for c in cameras):
            raise ValueError('Select at least one available camera.')
        config['cameras'] = [key for key in CAMERAS if key in cameras]
        pre = packet.get('pre_seconds', 1)
        if type(pre) is not int or pre not in (1, 2, 3):
            raise ValueError('Select 1, 2 or 3 seconds of pre-roll.')
        config['pre_seconds'] = 0 if from_home else pre
        overrides = packet.get('node_instructions', {})
        if not isinstance(overrides, dict) or any(not isinstance(v, str) or len(v)>512 for v in overrides.values()):
            raise ValueError('Use up to 512 characters for each node instruction.')
        config['node_instructions'] = {k:v.strip() for k,v in overrides.items() if v.strip()}
        config['family'] = info['family']
        config['auto_export'] = packet.get('auto_export') is True
        self.background('warming',task_id, lambda:self.collect(config))
        # The bridge and editor can reconnect from different tabs while armed.
        self.live.update(arm_id=secrets.token_hex(16), revision=config['revision'], cameras=config['cameras'], project_id=config['project_id'],
                         num_episodes=config.get('num_episodes'), retry_of=config.get('retry_of'),
                         pre_seconds=config['pre_seconds'], start_from_home=from_home)

    def command(self, packet):
        with self.lock:
            op = packet['command']
            if op=='status':
                return self.status(collection_poll=packet.get('collection_poll') is True)
            if op=='detail' and packet.get('view')=='episodes':
                project = packet.get('project_id')
                offset = packet.get('offset', 0)
                if not project or type(offset)!=int or offset<0:
                    raise ValueError('Select a recording project and offset.')
                takes = [row for row in self.catalog()[0] if row['project_id']==project]
                keys = ('id','task_id','started_at','episode_number','project_id','label_revision',
                        'state','fps','frames','dataset_id','package','revision','pre_frames','dropped')
                rows = []
                for t in takes[offset:offset+96]:
                    row = {k:t[k] for k in keys if k in t}
                    row['profile'] = {'arm':t['profile'].get('arm')} if t.get('profile') else {}
                    row['metadata'] = {k:t['metadata'][k] for k in ('split','seed_id','cameras') if k in t['metadata']}
                    rows.append(row)
                return dict(episodes=rows,total=len(takes))
            if op=='preview':
                images = {}
                if self.live['state']=='armed':
                    for name in self.live.get('cameras', CAMERAS):
                        slot = FrameSlot(BUS/name)
                        try:
                            frame = slot.read(time.monotonic()-.3)
                            if frame is not None:
                                images[name] = preview_url(frame.rgb[...,::-1])
                        finally:
                            slot.close()
                return dict(images=images)
            if op=='arm':
                self.arm(packet)
                return self.status()
            if op=='stop':
                if self.live['state'] in ('warming','armed','recording'):
                    self.stop.set()
                    self.live['state']='finalizing'
                return self.status()
            ident = packet.get('id','')
            if not isinstance(ident,str) or not re.fullmatch('[0-9a-f]{32}',ident):
                raise ValueError('Choose an existing recording.')
            folder = self.root/ident
            info = folder/'episode.json'
            entry = json.loads(info.read_text())
            if op=='detail' and packet.get('view')=='trajectory':
                import numpy as np
                arm = packet.get('arm')
                start = packet.get('offset', 0)
                if arm not in ('left','right') or type(start)!=int or not 0<=start<entry['frames']:
                    raise ValueError('Select an arm and a recorded frame.')
                # Seven measured coordinates followed by the seven target coordinates.
                # Bound each lossless page below the recorder socket message limit.
                end = min(entry['frames'],start+1600)
                cols = slice(0,7) if arm=='left' else slice(7,14)
                with np.load(folder/'trajectory.npz',allow_pickle=False) as data:
                    rows = np.concatenate([data[key][start:end,cols] for key in
                                           ('observation.state','action')],axis=1)
                if rows.shape!=(end-start,14) or not np.isfinite(rows).all():
                    raise ValueError('Incomplete trajectory samples.')
                return dict(start=start,end=end,frames=entry['frames'],arm=arm,
                            f32le=base64.b64encode(rows.astype('<f4').tobytes()).decode('ascii'))
            if op=='detail':
                return self.detail(entry)
            if op=='frame':
                index = packet.get('index')
                camera = packet.get('camera','front')
                if type(index) is not int or not 0<=index<entry['frames'] or camera not in entry.get('cameras', CAMERAS):
                    raise ValueError('Invalid frame or camera.')
                if entry.get('storage')=='lerobot_v3':
                    import cv2
                    movie, = (folder/'lerobot/videos'/('observation.images.'+camera)).glob('*/*.mp4')
                    reader = cv2.VideoCapture(str(movie))
                    try:
                        reader.set(cv2.CAP_PROP_POS_FRAMES, index)
                        ok, image = reader.read()
                        if not ok:
                            raise ValueError('Video frame unavailable.')
                        return dict(image=preview_url(image))
                    finally:
                        reader.release()
                return dict(image=thumbnail(folder/'frames'/f'{index:07d}.npz',camera))
            if self.live['state']!='idle':
                raise ValueError('The recorder is busy.')
            if op in ('archive', 'restore'):
                if op == 'archive':
                    entry.setdefault('archived_at', time.time())
                else:
                    entry.pop('archived_at', None)
                save_json(info, entry)
                self.sync_datasets()
                return self.status()
            if entry['state']!='review':
                raise ValueError('Incomplete run retained for review only.')
            if packet.get('label_revision')!=entry['label_revision']:
                raise ValueError('The labels changed. Reload the recording.')
            if op=='label':
                entry['segments'] = validate(packet.get('segments', entry['segments']), entry['frames'])
                if 'groups' in packet:
                    entry['groups'] = validate(packet['groups'], entry['frames'])
                if 'training_range' in packet:
                    entry['training_range'] = training_range(packet['training_range'], entry['frames'])
                if 'instruction_source' in packet:
                    entry['metadata']['instruction_source'] = instruction_source(packet['instruction_source'])
                if 'instruction' in packet:
                    text = packet['instruction']
                    if not isinstance(text,str) or not text.strip() or len(text)>512:
                        raise ValueError('Enter the task instruction.')
                    entry['metadata']['instruction'] = text.strip()
                if entry['metadata'].get('instruction_source') == 'grouped':
                    if not entry.get('groups'):
                        raise ValueError('Choose skill ranges for this recording.')
                    labels = entry['metadata'].get('group_instructions', {})
                    for row in entry['groups']:
                        if row['skill'] in labels:
                            labels[row['skill']] = row['instruction']
                    if 'axis_pick' in labels:
                        entry['metadata']['instruction'] = labels['axis_pick']
                entry['label_revision'] += 1
                save_json(info,entry)
                return self.detail(entry)
            if op=='export':
                if not entry['label_revision']:
                    raise ValueError('Review the task instructions and save labels before export.')
            else:
                raise ValueError('Unknown recorder command.')
            self.background('exporting',entry['task_id'],lambda:self.export(folder,entry['label_revision']))
            return self.status()


class Handler(socketserver.BaseRequestHandler):
    def handle(self):
        chunked = False
        try:
            request = json.loads(self.request.recv(MAX))
            chunked = request.pop('_chunked_reply', False) is True
            data = self.server.station.command(request)
            payload = json.dumps(data,allow_nan=False,ensure_ascii=False).encode()
            if len(payload)>MAX:
                raise ValueError('Response exceeds the local message limit.')
        except Exception as exc:
            payload = json.dumps({'error':str(exc)[:512]}).encode()
        try:
            send_reply(self.request, payload, chunked=chunked)
        except (BrokenPipeError, ConnectionResetError):
            pass


class Server(socketserver.UnixStreamServer):
    socket_type = socket.SOCK_SEQPACKET


def main():
    import rclpy
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--console',type=Path,default=ROOT/'.runtime/task-console')
    parser.add_argument('--root',type=Path,default=Path.home()/'rebot_lerobot/recordings/physical-skills')
    parser.add_argument('--python',type=Path,default=Path.home()/'miniforge3/envs/lerobot/bin/python')
    args=parser.parse_args()
    args.console.mkdir(parents=True,exist_ok=True)
    BUS.mkdir(mode=0o700,exist_ok=True)
    rclpy.init(args=[])
    path = args.console/SOCKET
    with (BUS/'station.lock').open('w') as lock, socket_path(args.console,SOCKET) as address:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        path.unlink(missing_ok=True)
        try:
            with telemetry_reader() as reader, Server(address,Handler) as server:
                path.chmod(0o600)
                server.station=Station(args.console,args.root,args.python,reader)
                with server.station.lock:
                    server.station.sync_datasets()
                server.timeout=.5
                while rclpy.ok():
                    server.handle_request()
        finally:
            path.unlink(missing_ok=True)


if __name__=='__main__':
    main()
