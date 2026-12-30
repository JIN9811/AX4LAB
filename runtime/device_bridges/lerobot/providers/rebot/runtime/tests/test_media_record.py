import threading
import time
from pathlib import Path
import numpy as np
from rebot_vr_mock.media_record import Recorder


class Writer:
    def __init__(self,**kwargs):self.saved=0;self.frames=[];self.cleared=0
    def add_frame(self,f):self.frames.append(f)
    def save_episode(self,**kwargs):self.saved+=1;self.frames=[]
    def clear_episode_buffer(self):self.cleared+=1;self.frames=[]
    def finalize(self):pass


def wait_state(r,state):
    end=time.monotonic()+3
    while r.status()['state']!=state and time.monotonic()<end:time.sleep(.01)
    assert r.status()['state']==state,r.status()


def test_failed_episode_cannot_be_saved(tmp_path):
    writer=Writer();r=Recorder({},tmp_path,30,factory=lambda **k:writer)
    try:
        r.start('pick block');wait_state(r,'recording')
        r.submit({'observation.sample_time':np.array([1.])})
        r.fail('camera stale')
        try:r.save()
        except RuntimeError:pass
        else:raise AssertionError('failed episode was accepted')
        assert writer.saved==0
        r.discard();wait_state(r,'idle')
        assert writer.cleared==1
    finally:r.close()


def test_overflow_is_nonblocking_and_invalidates_episode(tmp_path):
    entered=threading.Event();release=threading.Event()
    class Slow(Writer):
        def add_frame(self,f):entered.set();release.wait(2)
    writer=Slow();r=Recorder({},tmp_path,30,queue_size=1,factory=lambda **k:writer)
    try:
        r.start('pick');wait_state(r,'recording')
        r.submit({'observation.sample_time':np.array([1.])});assert entered.wait(1)
        r.submit({'observation.sample_time':np.array([1.033])})
        before=time.monotonic();r.submit({'observation.sample_time':np.array([1.066])})
        assert time.monotonic()-before<.05
        assert r.status()['state']=='failed'
        assert 'queue' in r.status()['error']
    finally:release.set();r.close()


def test_save_waits_for_frames_and_shutdown_discards_unsaved(tmp_path):
    writer=Writer();r=Recorder({},tmp_path,30,factory=lambda **k:writer)
    r.start('pick');wait_state(r,'recording')
    r.submit({'observation.sample_time':np.array([1.])})
    r.save();wait_state(r,'idle')
    assert writer.saved==1
    r.start('again');wait_state(r,'recording')
    r.submit({'observation.sample_time':np.array([2.])})
    r.close();assert writer.saved==1 and writer.cleared>=1


def test_disk_failure_latches_until_discard(tmp_path):
    class Broken(Writer):
        def add_frame(self,f):raise OSError('disk full')
    r=Recorder({},tmp_path,30,factory=lambda **k:Broken())
    try:
        r.start('pick');wait_state(r,'recording')
        r.submit({'observation.sample_time':np.array([1.])})
        wait_state(r,'failed');assert r.status()['error']=='disk full'
        r.discard();wait_state(r,'idle')
    finally:r.close()


def test_sampling_gap_is_not_silently_time_compressed(tmp_path):
    r=Recorder({},tmp_path,30,factory=lambda **k:Writer())
    try:
        r.start('pick');wait_state(r,'recording')
        r.submit({'observation.sample_time':np.array([1.])})
        r.submit({'observation.sample_time':np.array([1.2])})
        assert r.status()['state']=='failed'
        assert 'cadence' in r.status()['error']
    finally:r.close()


def test_save_finalizes_and_next_episode_reopens_writer(tmp_path):
    calls=[]
    class Durable(Writer):
        def finalize(self):calls.append('finalize')
    def factory(**k):calls.append('open');return Durable()
    r=Recorder({},tmp_path,30,factory=factory)
    try:
        r.start('one');wait_state(r,'recording');r.submit({'observation.sample_time':np.array([1.])})
        r.save();wait_state(r,'idle')
        assert calls==['open','finalize']
        r.start('two');wait_state(r,'recording')
        assert calls==['open','finalize','open']
    finally:r.close()


def test_partial_save_failure_requires_new_dataset(tmp_path):
    import pytest
    class BrokenSave(Writer):
        def save_episode(self,**kwargs):raise OSError('encoder failed after parquet write')
    r=Recorder({},tmp_path,30,factory=lambda **k:BrokenSave())
    try:
        r.start('pick');wait_state(r,'recording')
        r.submit({'observation.sample_time':np.array([1.])});r.save();wait_state(r,'failed')
        with pytest.raises(RuntimeError,match='restart'):r.discard()
        assert (tmp_path/'RECORDING_FAILED.json').exists()
    finally:r.close()


def test_strict_image_writer_propagates_disk_error(tmp_path,monkeypatch):
    import pytest
    from rebot_vr_mock.media_record import StrictImageWriter
    w=StrictImageWriter()
    try:
        w.save_image(np.zeros((4,4,3),np.uint8),tmp_path/'absent'/'file.png',1)
        with pytest.raises(OSError):w.wait_until_done()
    finally:w.stop()


def test_empty_save_rejected_without_poisoning_dataset(tmp_path):
    import pytest
    r=Recorder({},tmp_path,30,factory=lambda **k:Writer())
    try:
        r.start('pick');wait_state(r,'recording')
        with pytest.raises(RuntimeError,match='empty'):r.save()
        assert not r.status()['fatal']
        assert r.status()['state']=='recording'
    finally:r.close()


def test_slow_image_can_overlap_next_sample_but_not_commit(tmp_path):
    from types import SimpleNamespace
    from rebot_vr_mock.media_record import CheckedDataset
    first, second, release = threading.Event(), threading.Event(), threading.Event()
    class Dataset(Writer):
        def add_frame(self, frame):
            self.writer.image_writer.save_image(None, len(self.frames))
            self.frames.append(frame)
        def save_episode(self, **kwargs):
            assert release.is_set()
            super().save_episode(**kwargs)
        def finalize(self):
            self.writer.image_writer.stop()
    def write(_, index, level):
        if index == 0:
            first.set()
            assert release.wait(3)
        else:
            second.set()
    data = Dataset()
    data.writer = SimpleNamespace()
    dataset = CheckedDataset(data)
    dataset.images._write = write
    r = Recorder({}, tmp_path, factory=lambda **k: dataset)
    try:
        r.start('overlap')
        wait_state(r, 'recording')
        r.submit({'observation.sample_time': np.array([1.])})
        assert first.wait(1)
        r.submit({'observation.sample_time': np.array([1.033])})
        assert second.wait(1)
        r.save()
        assert data.saved == 0
        release.set()
        wait_state(r, 'idle')
        assert data.saved == 1
    finally:
        release.set()
        r.close()


def test_last_image_failure_before_commit_allows_discard(tmp_path):
    from types import SimpleNamespace
    from rebot_vr_mock.media_record import CheckedDataset
    class Dataset(Writer):
        def add_frame(self, frame):
            self.writer.image_writer.save_image(None, 'last')
        def finalize(self):
            self.writer.image_writer.stop()
    def fail(*args):
        raise OSError('temporary image write failed')
    data = Dataset()
    data.writer = SimpleNamespace()
    dataset = CheckedDataset(data)
    dataset.images._write = fail
    r = Recorder({}, tmp_path, factory=lambda **k: dataset)
    try:
        r.start('write error')
        wait_state(r, 'recording')
        r.submit({'observation.sample_time': np.array([1.])})
        r.save()
        wait_state(r, 'failed')
        assert not r.status()['fatal'] and data.saved == 0
        assert 'temporary image write failed' in r.status()['error']
        r.discard()
        wait_state(r, 'idle')
        assert data.cleared == 1 and not dataset.images.pending
    finally:
        r.close()
