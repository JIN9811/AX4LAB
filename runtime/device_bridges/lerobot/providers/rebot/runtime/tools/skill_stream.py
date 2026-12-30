"""One native RGB-D writer per take, isolated from the ROS Python environment."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src/rebot_vr_mock'))
from rebot_vr_mock.media_core import build_features


def schema(cameras):
    for key, info in build_features(cameras).items():
        kind = info['dtype']
        dtype = np.dtype('float32' if key.startswith('observation.depth.') else
                         'uint8' if kind == 'video' else kind)
        yield key, dtype, info['shape']


class NativeWriter:
    """Private binary pipe. Only the sampling thread's bounded worker writes to it."""
    def __init__(self, python, root, cameras, fps):
        self.temp = tempfile.TemporaryDirectory(dir=root, prefix='.stream-')
        self.stage = Path(self.temp.name)
        self.fields = list(schema(cameras))
        self.deadline = time.monotonic()+90
        env = {k:v for k,v in os.environ.items() if k not in ('PYTHONPATH','PYTHONHOME','LD_LIBRARY_PATH')}
        # Keep numeric libraries in the writer from competing with the control loop.
        env.update(HF_HUB_OFFLINE='1', HF_DATASETS_OFFLINE='1', OPENBLAS_NUM_THREADS='1',
                   MKL_NUM_THREADS='1', OMP_NUM_THREADS='1', NUMEXPR_NUM_THREADS='1')
        (self.stage/'config.json').write_text(json.dumps(dict(cameras=cameras, fps=fps)))
        with (self.stage/'writer.log').open('w') as log:
            self.proc = subprocess.Popen([python, Path(__file__).resolve(), self.stage],
                          stdin=subprocess.PIPE, stdout=log, stderr=subprocess.STDOUT, cwd=ROOT, env=env)

    def failure(self):
        message = (self.stage/'writer.log').read_text(errors='replace').strip()
        return RuntimeError('LeRobot writer failed. '+message[-330:])

    def ready(self):
        if self.proc.poll() is not None:
            raise self.failure()
        if (self.stage/'ready').exists():
            return True
        if time.monotonic()>self.deadline:
            raise TimeoutError('LeRobot writer did not start.')
        return False

    def submit(self, sample):
        pipe = self.proc.stdin
        try:
            pipe.write(b'F')
            for key, dtype, shape in self.fields:
                a = np.ascontiguousarray(sample[key], dtype=dtype).reshape(shape)
                pipe.write(memoryview(a).cast('B'))
        except BrokenPipeError as exc:
            raise self.failure() from exc

    def finish(self, folder, report):
        pipe = self.proc.stdin
        try:
            pipe.write(b'E'+json.dumps(report,allow_nan=False).encode())
            pipe.close()
        except BrokenPipeError as exc:
            raise self.failure() from exc
        if self.proc.wait(timeout=150):
            raise self.failure()
        (self.stage/'lerobot').rename(folder/'lerobot')
        (self.stage/'writer.log').rename(folder/'writer.log')

    def close(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=4)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        try:
            self.proc.stdin.close()
        except BrokenPipeError:
            pass
        self.temp.cleanup()


def write_native(stage):
    from rebot_vr_mock.media_record import create_dataset
    from rebot_vr_mock.skill_segments import training_segments
    import av
    config = json.loads((stage/'config.json').read_text())
    fields = list(schema(config['cameras']))
    root = stage/'lerobot'
    data = create_dataset(**config, root=root, streaming=True)
    source = sys.stdin.buffer
    (stage/'ready').touch()
    count = 0
    try:
        while True:
            tag = source.read(1)
            if tag == b'E':
                break
            if tag != b'F':
                raise EOFError('Capture pipe closed before episode completion.')
            frame = {}
            for key, dtype, shape in fields:
                a = np.empty(shape, dtype=dtype)
                if source.readinto(a)!=a.nbytes:
                    raise EOFError('Incomplete sample.')
                frame[key] = a
            data.add_frame(dict(frame,task='recording'))
            count += 1
        report = json.load(source)
        # MTC boundaries become known when the final action returns. The writer
        # still owns its episode buffer and can commit the correct task per row.
        labels = [report['metadata'].get('instruction') or 'incomplete'] * count
        if report['state']=='review':
            for row in training_segments(report)[1]:
                labels[row['start']:row['end']] = [row['task']] * (row['end']-row['start'])
        if count!=report['frames'] or count!=len(labels):
            raise ValueError('LeRobot sample count differs from captured trajectory.')
        data.writer.episode_buffer['task'] = labels
        data.save_episode()
    finally:
        data.finalize()
    for key in data.meta.video_keys:
        movie, = (root/'videos'/key).glob('*/*.mp4')
        with av.open(str(movie)) as video:
            if video.streams.video[0].frames != count:
                raise ValueError('Incomplete video for '+key)
    print('Native LeRobot frames',count,flush=True)


if __name__=='__main__':
    write_native(Path(sys.argv[1]))
