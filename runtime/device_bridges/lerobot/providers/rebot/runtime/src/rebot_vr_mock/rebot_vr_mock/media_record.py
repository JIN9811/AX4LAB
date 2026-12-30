"""Bounded asynchronous LeRobot recording; errors never control the robot."""
import json
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import queue
import threading
import time
from .gripper_width import mapping_metadata
from .side_identity import SIDE_SCHEMA
from .media_core import build_features, JOINT_NAMES, JOINT_UNITS


class StrictImageWriter:
    """Overlap two three-camera RGB-D samples on the recorder thread only."""
    max_pending = 12

    def __init__(self):
        self.pool=ThreadPoolExecutor(max_workers=4,thread_name_prefix='media-image')
        self.pending=deque()

    @staticmethod
    def _write(image,path,compress_level):
        from PIL import Image
        if image.ndim==3 and image.shape[2]==1:image=image[...,0]
        img=Image.fromarray(image)
        kwargs={'compress_level':compress_level} if Path(path).suffix=='.png' else {'compression':'raw'}
        img.save(path,**kwargs)  # deliberately propagate, unlike upstream write_image

    def save_image(self,image,fpath,compress_level=1):
        # A slow RGB encode must not keep the other writers idle. Backpressure
        # stays on this writer, never the sampling or camera callback threads.
        while self.pending and (self.pending[0].done() or len(self.pending)>=self.max_pending):
            self.pending.popleft().result()
        self.pending.append(self.pool.submit(self._write,image,fpath,compress_level))

    def wait_until_done(self, *, discard=False):
        error=None
        while self.pending:
            try:self.pending.popleft().result()
            except Exception as exc:error=error or exc
        if error and not discard:raise error

    def stop(self):
        try:self.wait_until_done()
        finally:self.pool.shutdown(wait=True)


class CheckedDataset:
    def __init__(self,dataset):
        self.dataset=dataset
        self.images=StrictImageWriter()
        dataset.writer.image_writer=self.images

    def __getattr__(self,name):return getattr(self.dataset,name)

    def flush_images(self):
        self.images.wait_until_done()

    def clear_episode_buffer(self):
        # A discarded take can have failed writes. Finish every outstanding
        # write before deleting files or reusing the episode index.
        self.images.wait_until_done(discard=True)
        self.dataset.clear_episode_buffer()


def check_recording_mapping(path,current):
    prior=json.loads(path.read_text()) if path.exists() else {}
    saved=prior.get('gripper_conversion')
    if saved is not None:
        if saved!=current:raise ValueError('Dataset gripper calibration differs; use a new recording root')
    elif any(p['slope_m_per_rad']!=.01 or p['offset_m']!=0. for p in current['adapters'].values()):
        raise ValueError('Legacy dataset has no calibrated mapping; use a new recording root')


def create_dataset(cameras, root, fps, *, streaming=False):
    from lerobot.datasets.lerobot_dataset import LeRobotDataset
    from lerobot.configs.video import RGBEncoderConfig, DepthEncoderConfig
    if (root/'RECORDING_FAILED.json').exists():
        raise RuntimeError('failed dataset cannot be resumed; restart media with a new root')
    options=dict(repo_id='local/'+root.name, root=root,
        image_writer_threads=0, encoder_threads=2, video_backend='pyav',
        rgb_encoder=RGBEncoderConfig(vcodec='h264',crf=18,preset='ultrafast'),
        depth_encoder=DepthEncoderConfig(depth_min=0.,depth_max=2.,use_log=False,
                                         extra_options={'x265-params':'lossless=1:pools=2:frame-threads=1'}))
    if streaming:
        # Each RGB and depth stream gets its own native encoder. Backpressure
        # stays inside the isolated writer. Never drop just one camera.
        options.update(streaming_encoding=True, encoder_queue_maxsize=32, encoder_drop_on_full=False,
                       depth_encoder=DepthEncoderConfig(depth_min=0.,depth_max=2.,use_log=False,
                           preset='ultrafast',g=2,extra_options={'x265-params':
                               'lossless=1:pools=2:frame-threads=2:log-level=error'}))
    conversion=mapping_metadata()
    if (root/'meta'/'info.json').exists():
        check_recording_mapping(root/'meta'/'vr_media.json',conversion)
        dataset=LeRobotDataset.resume(**options)
    else:
        dataset=LeRobotDataset.create(**options,fps=fps,
            robot_type='bi_rebot_b601_rs_vr_ros_v2',features=build_features(cameras))
    (root/'meta'/'vr_media.json').write_text(json.dumps({
        'schema':'bi_rebot_b601_rs_vr_ros_v2','side_schema':SIDE_SCHEMA,
        'adapter_serials':{record['side']:serial for serial,record in conversion['adapters'].items()},
        'joint_names':JOINT_NAMES,'joint_units':JOINT_UNITS,
        'state_source':'/hardware/joint_states','action_source':'/hardware/accepted_targets',
        'action_meaning':'accepted positional reference; gripper motor converted to ROS finger coordinate',
        'gripper_mapping':'per-jaw carriage coordinate in metres; not full jaw width',
        'gripper_conversion':conversion,
        'timestamps':'host monotonic seconds; cameras are host acquisition, not exposure timestamps',
        'depth':'metres; zero invalid; LeRobot 12-bit linear [0,2]m, quantization step 2/4095m',
        'cameras':cameras,'record_fps':fps,
    },indent=2))
    return dataset if streaming else CheckedDataset(dataset)


class Recorder:
    def __init__(self,cameras,root,fps=30,queue_size=24,factory=create_dataset):
        self.cameras=cameras;self.root=Path(root);self.fps=fps;self.factory=factory
        self.queue=queue.Queue(queue_size);self.lock=threading.RLock()
        self.state='idle';self.error='';self.frames=0;self.episodes=0;self.task=''
        self.last_sample=None;self.dataset=None;self.fatal=False
        self.thread=threading.Thread(target=self._run,name='lerobot-record-writer',daemon=True)
        self.thread.start()

    def status(self):
        with self.lock:
            return dict(state=self.state,error=self.error,frames=self.frames,episodes=self.episodes,
                        queue=self.queue.qsize(),root=str(self.root),task=self.task,fatal=self.fatal)

    def start(self,task):
        if not isinstance(task,str) or not task.strip():raise ValueError('nonempty --task required')
        with self.lock:
            if self.fatal:raise RuntimeError('dataset save failed; restart media before recording')
            if self.state!='idle':raise RuntimeError('save/discard the current episode first')
            self.task=task.strip();self.error='';self.frames=0;self.last_sample=None
            self.state='preparing';self.queue.put_nowait(('start',None))

    def fail(self,reason):
        with self.lock:
            if self.state in ('recording','preparing','saving'):
                self.state='failed';self.error=str(reason)

    def submit(self,frame):
        with self.lock:
            if self.state!='recording':return
            stamp=float(frame['observation.sample_time'][0])
            if self.last_sample is not None and not 0<stamp-self.last_sample<=2/self.fps:
                self.fail('sample cadence gap; episode invalid');return
            self.last_sample=stamp
            try:self.queue.put_nowait(('frame',{**frame,'task':self.task}))
            except queue.Full:self.fail('writer queue full; episode invalid')

    def save(self):
        with self.lock:
            if self.state!='recording':raise RuntimeError('only a healthy recording can be saved')
            if self.last_sample is None:raise RuntimeError('cannot save an empty episode')
            self.state='saving'
            try:self.queue.put_nowait(('save',None))
            except queue.Full:self.fail('writer queue full at save; discard required')

    def discard(self):
        with self.lock:
            if self.fatal:raise RuntimeError('dataset save failed; restart media, do not reuse this dataset')
            if self.state in ('idle','discarding'):return
            if self.state=='saving':raise RuntimeError('save already in progress')
            self.state='discarding'
            # Pending frames belong only to this episode, never a saved one.
            while True:
                try:self.queue.get_nowait();self.queue.task_done()
                except queue.Empty:break
            self.queue.put_nowait(('discard',None))

    def _run(self):
        while True:
            op,data=self.queue.get()
            try:
                if op=='close':
                    if self.dataset:
                        try:self.dataset.clear_episode_buffer()
                        finally:self.dataset.finalize()
                    return
                if op=='start':
                    if self.dataset is None:
                        self.dataset=self.factory(cameras=self.cameras,root=self.root,fps=self.fps)
                    with self.lock:
                        if self.state=='preparing':self.state='recording'
                elif op=='frame':
                    with self.lock:valid=self.state in ('recording','saving')
                    if valid:
                        self.dataset.add_frame(data)
                        with self.lock:self.frames+=1
                elif op=='save':
                    with self.lock:
                        if self.state!='saving':continue
                        if not self.frames:raise RuntimeError('cannot save an empty episode')
                    # A failed temporary image is recoverable by discarding
                    # this take, whereas a partial metadata commit is fatal.
                    flush=getattr(self.dataset,'flush_images',None)
                    if flush is not None:
                        try:flush()
                        except Exception as exc:
                            self.fail(exc)
                            continue
                    self.dataset.save_episode(parallel_encoding=False)
                    self.dataset.finalize()
                    self.dataset=None
                    with self.lock:self.state='idle';self.episodes+=1
                elif op=='discard':
                    if self.dataset:self.dataset.clear_episode_buffer()
                    with self.lock:self.state='idle';self.error='';self.frames=0
            except Exception as exc:
                with self.lock:
                    self.state='failed';self.error=str(exc)
                    if op in ('save','start'):
                        self.fatal=True
                        try:
                            self.root.mkdir(parents=True,exist_ok=True)
                            (self.root/'RECORDING_FAILED.json').write_text(json.dumps(
                                {'stage':op,'error':str(exc),'message':'Do not train on or resume this dataset without repair.'}))
                        except OSError:pass
                if op=='close':return
            finally:self.queue.task_done()

    def close(self):
        # Shutdown is local: no robot services, and unsaved episodes are discarded.
        with self.lock:
            if self.state!='saving':
                self.state='closing'
                while True:
                    try:self.queue.get_nowait();self.queue.task_done()
                    except queue.Empty:break
        self.queue.put(('close',None))
        self.thread.join(60)
        if self.thread.is_alive():raise RuntimeError('writer still finalizing; inspect media log')
