"""Bounded motion-plan recording. Estimation, labeling and export are offline."""
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
import os
from pathlib import Path
import socket
import threading
import time

import cv2
import numpy as np

from .gripper_width import mapping_metadata
from .media_core import joint_vector, pack_sample, Telemetry
from .skill_camera import BUS, FrameSlot
from .skill_segments import group_segments, match, profile, segment
from .skill_specimen import initial_specimen

FPS = 30
PRE_SECONDS = 1.


def save_json(path, data):
    path = Path(path)
    temp = path.with_name('.' + path.name + '.tmp')
    temp.write_text(json.dumps(data, indent=2, allow_nan=False, ensure_ascii=False))
    temp.replace(path)


def save_frame(path, data, cameras):
    """Disk spool independent of LeRobot imports and interactive editing."""
    images = {}
    for key in cameras:
        rgb = data['observation.images.' + key]
        depth = data['observation.depth.' + key]
        ok, color = cv2.imencode('.jpg', rgb[..., ::-1], [cv2.IMWRITE_JPEG_QUALITY, 97])
        if not ok:
            raise OSError('RGB encoding failed')
        ok, z = cv2.imencode('.png', np.rint(depth * 10000).astype(np.uint16),
                            [cv2.IMWRITE_PNG_COMPRESSION, 1])
        if not ok:
            raise OSError('Depth encoding failed')
        images[key] = color
        images[key + '_depth'] = z
    np.savez(path, **images)


def load_images(path, cameras):
    with np.load(path, allow_pickle=False) as data:
        for key in cameras:
            rgb = cv2.imdecode(data[key], cv2.IMREAD_COLOR)
            yield 'observation.images.' + key, cv2.cvtColor(rgb, cv2.COLOR_BGR2RGB)
            depth = cv2.imdecode(data[key+'_depth'], cv2.IMREAD_UNCHANGED)
            yield 'observation.depth.' + key, depth[..., None].astype(np.float32) / 10000.


def thumbnail(path, name):
    with np.load(path, allow_pickle=False) as data:
        image = cv2.imdecode(data[name], cv2.IMREAD_REDUCED_COLOR_2)
    return preview_url(image)


def preview_url(image):
    import base64
    h, w = image.shape[:2]
    image = cv2.resize(image, (320, round(320*h/w)), interpolation=cv2.INTER_AREA)
    return 'data:image/jpeg;base64,' + base64.b64encode(cv2.imencode('.jpg', image,
        [cv2.IMWRITE_JPEG_QUALITY, 76])[1]).decode()


class Signals:
    def __init__(self):
        self.states = deque(maxlen=256)
        self.actions = deque(maxlen=256)
        self.health = {}
        self.lock = threading.Lock()

    def receive(self, msg):
        with self.lock:
            if msg['kind'] == 'health':
                self.health = msg
                return
            action = msg['kind'] == 'action'
            try:
                vector = joint_vector(msg['values'], action=action)
            except ValueError:
                return
            seq = self.actions if action else self.states
            if not seq or msg['time'] > seq[-1][0]:
                seq.append((msg['time'], vector))

    def synchronized(self, stamp):
        with self.lock:
            info = self.health
            if time.time()-info.get('timestamp',0) > .6 or info.get('feedback_errors'):
                raise ValueError('No fresh output status')
            state, action = match(stamp, self.states, self.actions, 1/FPS)
            return Telemetry(state[0], action[0], state[1], action[1],
                             info.get('enabled',False), info.get('fault',''))


class Take:
    def __init__(self, root, run, config, cameras, scene, wall_offset, grasp_root=None, writer=None):
        self.folder = root / run['id']
        self.writer = writer
        self.before = None
        self.start = datetime.fromisoformat(run['started_at']).timestamp() - wall_offset
        self.folder.mkdir(parents=True)
        if writer is None:  # Legacy offline take API only
            (self.folder/'frames').mkdir()
        self.config, self.cameras = config, cameras
        self.grasp_root = grasp_root
        self.markers = []
        self.offset = wall_offset
        self.rows = []
        self.drops = Counter()
        self.interrupted_cameras = set()
        self.pool = ThreadPoolExecutor(max_workers=1 if writer else 4, thread_name_prefix='skill-writer')
        self.pending = deque()
        self.calibration = mapping_metadata()
        save_json(self.folder/'run.json', run)
        save_json(self.folder/'scene.json', scene)
        self.scene_revision = scene.get('revision')
        save_json(self.folder/'episode.json', dict(id=run['id'], state='recording', task_id=run['task_id'],
                  revision=run['revision'], frames=0, segments=[], label_revision=0, metadata=config,
                  started_at=run['started_at'],profile=profile(run['snapshot']), pre_frames=0,fps=FPS,dropped={}))

    def submit(self, sample):
        while self.pending and self.pending[0].done():
            self.pending.popleft().result()
        if len(self.pending) >= 48:
            self.drops['writer backlog'] += 1
            return
        if self.writer is not None:
            if not self.rows or sample['observation.sample_time'][0] < self.start:
                self.before = sample
            self.pending.append(self.pool.submit(self.writer.submit, sample))
        else:
            path = self.folder/'frames'/f'{len(self.rows):07d}.npz'
            self.pending.append(self.pool.submit(save_frame, path, sample, self.cameras))
        self.rows.append({k:sample[k] for k in ('observation.sample_time', 'observation.source_time',
                                               'observation.state', 'action')})

    def miss(self, reason, stamp, previous):
        self.drops[reason] += 1
        # A disconnected camera can leave an apparently gap-free prefix.
        # A brief, late RGB-D pair is still handled by the normal synchronizer.
        for key in self.cameras:
            frame = previous.get(key)
            if stamp - (frame.time if frame is not None else self.start) >= 1.:
                self.interrupted_cameras.add(key)

    def finish(self, run, error=''):
        self.pool.shutdown(wait=True)
        for job in self.pending:
            if job.exception():
                error = str(job.exception())
        save_json(self.folder/'run.json', run)
        data = {k:np.stack([row[k] for row in self.rows]) for k in self.rows[0]} if self.rows else {}
        np.savez(self.folder/'trajectory.npz', **data)
        n = len(self.rows)
        stamps = data['observation.sample_time'].ravel() if n else []
        info, segments, events = segment(run, stamps, data.get('action'), self.markers, self.offset,
                                         node_instructions=self.config.get('node_instructions'))
        t0 = datetime.fromisoformat(run['started_at']).timestamp() - self.offset
        pre = int(np.searchsorted(stamps, t0))
        if n:
            counters = {key:len(np.unique(data['observation.source_time'][:,i+2]))
                        for i,key in enumerate(self.cameras)}
        else:
            counters = {}
        gated = self.config.get('start_from_home', False)
        if self.interrupted_cameras:
            missing = sorted(self.interrupted_cameras)
            self.config = dict(self.config, interrupted_cameras=missing)
            if run['status']=='SUCCEEDED' and not error:
                error = 'Camera stream interrupted during recording: ' + ', '.join(missing)
        success = run['status']=='SUCCEEDED' and not error and (gated or pre > 0) and n>pre
        if not success and not error:
            error = run.get('error') or (f"Run ended with {run['status']}" if run['status']!='SUCCEEDED'
                                         else 'Missing synchronized HOME departure data.' if gated
                                         else 'Missing pre-roll or in-run camera and robot data.')
        measurement = next(iter((run.get('measurements') or {}).values()),{}) if isinstance(run.get('measurements'),dict) else {}
        report = dict(schema='ax4lab.physical_skill.v1', id=run['id'], task_id=run['task_id'],
                      revision=run['revision'], xml_sha256=run['xml_sha256'], started_at=run['started_at'],
                      state='review' if success else 'incomplete', run_status=run['status'], error=error,
                      frames=n, pre_frames=pre, fps=FPS, source='physical', cameras=self.cameras,
                      unique_exposures=counters, mapping=self.calibration, dropped=dict(self.drops),
                      max_gap_s=float(np.diff(stamps).max()) if n>1 else 0.,
                      profile=info, metadata=self.config, segments=segments, label_revision=0,
                      target='physical',plan_only=run.get('plan_only'),scene_revision=self.scene_revision,
                      outcome=dict(motion=run['status'],axis='unknown',measurement=measurement.get('measurement_state'),
                                   weight_g=measurement.get('weight_g')),
                      measurements=run.get('measurements'), markers=events)
        if self.config.get('group_instructions'):
            report['groups'] = group_segments(self.config['group_instructions'], stamps, events,
                                              run['id'], info['arm'])
        snapshot = initial_specimen(self.grasp_root, events, run)
        if gated and n:
            report['recording_started_at'] = datetime.fromtimestamp(
                stamps[0] + self.offset, tz=datetime.fromisoformat(run['started_at']).tzinfo).isoformat()
        if snapshot:
            save_json(self.folder/'specimen_pose.json', snapshot)
            report['specimen_pose'] = snapshot['pose']
        if self.writer is not None and n:
            try:
                self.writer.finish(self.folder, report)
                report['storage'] = 'lerobot_v3'
                # Retain just the pre-motion still, including the original Z16
                # precision. All review frames come from the native videos.
                before = self.folder/'before'
                before.mkdir()
                for key in self.cameras:
                    rgb = self.before['observation.images.' + key]
                    z = self.before['observation.depth.' + key]
                    if not (cv2.imwrite(str(before/(key+'.jpg')),rgb[...,::-1],[cv2.IMWRITE_JPEG_QUALITY,97])
                            and cv2.imwrite(str(before/(key+'_depth.png')),np.rint(z*10000).astype(np.uint16))):
                        raise OSError('Could not write the pre-motion still.')
            except Exception as exc:
                report.update(state='incomplete',error=str(exc))
                save_json(self.folder/'episode.json',report)
                raise
        save_json(self.folder/'episode.json', report)
        return report


def camera_frames(slots, previous, cameras, *, history=None):
    for key, slot in slots.items():
        fresh = slot.read(previous[key].time if key in previous else 0.)
        if fresh is None:
            continue
        cfg = cameras[key]
        if fresh.rgb.shape[:2] != (cfg['height'], cfg['width']):
            raise ValueError('Unexpected camera dimensions')
        d = fresh.depth
        d[~np.isfinite(d) | (d < cfg['depth_min_m']) | (d > cfg['depth_max_m'])] = 0.
        previous[key] = fresh
        if history is not None:
            history[key].append(fresh)


def select_exposures(history, stamp, used, snapshot=None):
    """Use RGB and depth from the same acquisition at or before the tick.

    Alignment finishes a few ms after capture. Read the bounded history when
    the joint sample is paired, so that a late publication can still make its
    original tick. If two frames straddle a jittery tick, use the earlier
    unseen one only within a quarter-frame of the nominal period.
    """
    frames = {}
    for key, stream in history.items():
        prior = (frame for frame in reversed(stream) if frame.time <= stamp)
        latest = next(prior, None)
        if latest is None and snapshot is not None:
            # A camera burst can evict all eligible frames from the live
            # ring during the three-tick joint wait. Keep the original pair.
            current = snapshot.get(key)
            if current is not None and current.time <= stamp:
                latest = current
        if latest is None:
            continue
        earlier = next(prior, None)
        if (earlier is not None and used.get(key, -np.inf) < earlier.time < latest.time
                and stamp - earlier.time <= 1.25 / FPS
                and (key in used or not any(stamp < f.time <= stamp + 1/FPS for f in stream))):
            latest = earlier
        frames[key] = latest
    return frames


def recording_start(run, config, markers, wall_offset):
    """A single MTC run can have several cameras, pickups and HOME passages."""
    start = datetime.fromisoformat(run['started_at']).timestamp() - wall_offset
    if not config.get('start_from_home'):
        return start - config.get('pre_seconds', PRE_SECONDS)
    return next((m['time'] for m in markers
                 if m.get('phase') in ('pick_ready', 'pregrasp') and m.get('run_id') == run['id']
                 and m.get('node_id') == config['pickup_node'] and m['time'] >= start), None)


def record(signals, root, console, config, cameras, scene, stop, update, *, grasp_root=None, writer=None):
    """Bind once to the next matching *physical execution*, never start it."""
    slots = {name:FrameSlot(BUS/name) for name in cameras}
    previous, pending = {}, deque()
    history = {name: deque(maxlen=6) for name in cameras}
    used = {}
    # Keep the synchronization ring warm until dispatch. In HOME mode no
    # observation or solver frames are committed from this buffer.
    pre_frames = round((config.get('pre_seconds') or PRE_SECONDS) * FPS)
    ring = deque(maxlen=pre_frames+1)
    wall_offset = time.time()-time.monotonic()
    first, tick, check, heartbeat = time.monotonic(), 0., 0., 0.
    take = run = first_frame = None
    end = None
    error = ''
    reason = 'Waiting for synchronized cameras and accepted targets'
    markers = deque(maxlen=1024)
    marker_path = BUS/'markers'
    marker_path.unlink(missing_ok=True)
    inbox = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    inbox.bind(str(marker_path))
    inbox.setblocking(False)
    try:
        while not stop.is_set():
            now = time.monotonic()
            if now >= heartbeat:
                (BUS/'capture').touch()
                heartbeat = now + .4
            while True:
                try:
                    item = json.loads(inbox.recv(65536))
                except BlockingIOError:
                    break
                markers.append(item)
            if now >= check:
                check = now + .10
                prepared = writer is None or writer.ready()
                if run is None:
                    if now-first > 900:
                        raise TimeoutError('Recording arm expired after 15 minutes.')
                    for path in (console/'runs').glob('*.json'):
                        if path.stat().st_mtime < first+wall_offset:
                            continue
                        candidate = json.loads(path.read_text())
                        if (candidate['task_id']!=config['task_id'] or candidate['revision']!=config['revision']
                            or candidate.get('target','physical')!='physical'
                            or candidate['mode']!='planning' or candidate.get('plan_only',True)):
                            continue
                        start = datetime.fromisoformat(candidate['started_at']).timestamp()-wall_offset
                        if start < first:
                            continue
                        run = candidate
                        break
                if run:
                    run = json.loads((console/'runs'/(run['id']+'.json')).read_text())
                    if end is None and run['status'] in ('SUCCEEDED','FAILED','CANCELED','UNKNOWN'):
                        end = (datetime.fromisoformat(run['finished_at']).timestamp()-wall_offset
                               if run.get('finished_at') else now)
                    if take is None:
                        first_frame = recording_start(run, config, markers, wall_offset)
                        if first_frame is not None:
                            take = Take(root, run, config, cameras, scene, wall_offset, grasp_root, writer)
                            for sample in ring:
                                if sample['observation.sample_time'][0] >= first_frame:
                                    take.submit(sample)
                            ring.clear()
                        elif end is not None:
                            raise RuntimeError('Task ended before a HOME pickup start was received. No take saved.')
                healthy = prepared and len(ring)>=pre_frames-1 and now-ring[-1]['observation.sample_time'][0] < .15
                waiting = run is not None and take is None
                update(state='recording' if take else 'armed' if healthy or waiting else 'warming',
                       id=run['id'] if run else '', frames=len(take.rows) if take else 0 if waiting else len(ring),
                       source_age_ms={k:round(1000*(now-f.time)) for k,f in previous.items()},
                       message='Starting LeRobot encoders.' if not prepared else reason or ('Waiting for HOME and the planned route.' if waiting else ''),
                       task_id=config['task_id'])
            camera_frames(slots, previous, cameras, history=history)
            if now < tick:
                stop.wait(min(.004,tick-now))
                continue
            # DDS publishes the accepted target *after* a full control cycle.
            # Buffer three ticks, but pair by acquisition time within one tick.
            # Never block the next camera sample waiting for that publication.
            if now-tick > 1/FPS:
                tick = now
            tick += 1/FPS
            # Pin the latest eligible exposure per camera. References only,
            # bounded by the existing three pending samples.
            at_tick = {}
            for name, stream in history.items():
                frame = next((f for f in reversed(stream) if f.time <= now), None)
                if frame is not None:
                    at_tick[name] = frame
            pending.append((now, at_tick))
            if len(pending)<=3:
                continue
            stamp, at_tick = pending.popleft()
            if end is not None and stamp > end:
                break
            if first_frame is not None and stamp < first_frame:
                continue
            try:
                telemetry = signals.synchronized(stamp)
                frozen = select_exposures(history, stamp, used, at_tick)
                sample = pack_sample(frozen, telemetry, telemetry.action_time, cameras, max_age=.125, max_skew=.100)
                used = {key:frame.time for key, frame in frozen.items()}
                sample['observation.sample_time'][0] = stamp
            except ValueError as exc:
                reason = str(exc)
                if take: take.miss(reason, stamp, previous)
                continue
            reason = ''
            if take: take.submit(sample)
            else: ring.append(sample)
    except Exception as exc:
        error = str(exc)
        raise
    finally:
        (BUS/'capture').unlink(missing_ok=True)
        inbox.close()
        marker_path.unlink(missing_ok=True)
        for slot in slots.values(): slot.close()
        if take:
            update(state='finalizing', interrupted_cameras=sorted(take.interrupted_cameras))
            take.markers = list(markers)
            take.finish(run, error or ('Recording stopped by operator' if stop.is_set() else ''))
    return run['id'] if take else None
