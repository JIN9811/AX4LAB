"""Native child stop ownership, tested only with temporary local processes."""
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace as NS

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import pick_planner_worker as planner


def test_container_stop_script_waits_for_owned_process_and_ignores_unrelated_pid(tmp_path):
    # The params path is the production ownership token, unique per planner.
    child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)',str(tmp_path/'params.yaml')])
    unrelated=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)'])
    try:
        (tmp_path/'worker.pid').write_text(str(child.pid))
        result=subprocess.run([sys.executable,'-c',planner.STOP,str(tmp_path)],capture_output=True,text=True,timeout=8)
        assert result.returncode == 0, result.stderr
        assert child.wait(timeout=1) != 0
        (tmp_path/'worker.pid').write_text(str(unrelated.pid))
        result=subprocess.run([sys.executable,'-c',planner.STOP,str(tmp_path)],capture_output=True,text=True,timeout=8)
        assert result.returncode == 0, result.stderr
        assert unrelated.poll() is None
    finally:
        for process in (child,unrelated):
            if process.poll() is None:process.kill()
            process.wait()


def test_failed_container_cleanup_is_reported_and_retains_owner_for_retry(tmp_path,monkeypatch):
    worker=planner.PickPlannerWorker(tmp_path/'planner.log')
    folder=TemporaryDirectory(dir=tmp_path)
    (Path(folder.name)/'worker.pid').write_text('123')
    process=NS(stdin=NS(close=lambda:None),stdout=NS(close=lambda:None),poll=lambda:None,
               kill=lambda:pytest.fail('do not drop ownership before native cleanup confirmed'))
    def waiting(**kwargs):raise subprocess.TimeoutExpired('docker exec',kwargs['timeout'])
    process.wait=waiting
    worker._process=process;worker._folder=folder
    def failed(command,**kwargs):
        if command[:2]==['docker','inspect']:return NS(returncode=0,stdout='true\n',stderr='')
        return NS(returncode=1,stdout='',stderr='native stop denied')
    monkeypatch.setattr(planner.subprocess,'run',failed)
    with pytest.raises(RuntimeError,match='native stop denied'):
        worker.close()
    assert worker._folder is folder and Path(folder.name).exists()
    assert worker._process is process
    assert not worker.status()['ready']
    folder.cleanup()


def test_close_wait_for_busy_operation_is_bounded(tmp_path):
    worker=planner.PickPlannerWorker(tmp_path/'planner.log')
    worker.lock.acquire()
    try:
        with pytest.raises(RuntimeError,match='active operation'):
            worker.close(timeout=.02)
    finally:worker.lock.release()


def test_shutdown_reports_hung_loader_without_waiting_forever():
    import grasp_lifecycle as life
    release=threading.Event()
    loader=threading.Thread(target=release.wait,daemon=True);loader.start()
    node=NS(models=NS(closing=threading.Event(),close=lambda:None,workers={}),
        pick_planner=None,command=lambda op:None,worker=None,
        camera_controls=NS(resident={}),face_dialog=None,destroy_node=lambda:None)
    try:
        errors=life.shutdown_search(node,NS(shutdown=lambda **kw:None),NS(ok=lambda:False),(loader,),timeout=.03)
        assert any('worker thread 0' in error and 'timed out' in error for error in errors)
    finally:release.set();loader.join(timeout=1)
