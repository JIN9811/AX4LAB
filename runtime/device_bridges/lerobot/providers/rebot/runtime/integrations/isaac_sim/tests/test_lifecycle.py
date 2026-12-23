import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from unittest.mock import Mock
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import control

def test_parallel_reconnect_cannot_stop_another_start(tmp_path,monkeypatch):
    monkeypatch.setattr(control,'STATE',tmp_path)
    monkeypatch.setattr(sys,'argv',['control.py','restart'])
    stop=Mock();monkeypatch.setattr(control,'stop',stop)
    with control.lifecycle_lock():
        with pytest.raises(RuntimeError,match='already in progress'):control.main()
    stop.assert_not_called()

def test_owner_survives_wrapper_exit(tmp_path,monkeypatch):
    # Reproduce python.sh: a shell leader disappears before the Kit child.
    script=tmp_path/'run_sim.py';script.write_text('import time\ntime.sleep(30)\n')
    monkeypatch.setattr(control,'HERE',tmp_path);monkeypatch.setattr(control,'STATE',tmp_path)
    proc=subprocess.Popen(['bash','-c','"$1" "$2" & exit 0','bash',sys.executable,str(script)],start_new_session=True)
    (tmp_path/'pid').write_text(str(proc.pid));proc.wait(timeout=3)
    try:
        deadline=time.monotonic()+3
        while not control.owned_pid() and time.monotonic()<deadline:time.sleep(.02)
        assert control.owned_pid()==proc.pid
    finally:
        os.killpg(proc.pid,signal.SIGKILL)

def test_failed_start_cleans_its_partial_resources(monkeypatch):
    monkeypatch.setattr(sys,'argv',['control.py','start'])
    monkeypatch.setattr(control,'owned_pid',lambda:None)
    monkeypatch.setattr(control,'start',Mock(side_effect=RuntimeError('planner failed')))
    stop=Mock();monkeypatch.setattr(control,'stop',stop)
    with pytest.raises(RuntimeError,match='planner failed'):control.main()
    stop.assert_called_once()

def test_duplicate_start_does_not_stop_existing_session(monkeypatch):
    monkeypatch.setattr(sys,'argv',['control.py','start'])
    monkeypatch.setattr(control,'owned_pid',lambda:123)
    monkeypatch.setattr(control,'start',Mock(side_effect=RuntimeError('already running')))
    stop=Mock();monkeypatch.setattr(control,'stop',stop)
    with pytest.raises(RuntimeError):control.main()
    stop.assert_not_called()

def test_interrupted_history_retired_only_after_owned_executors_stop(tmp_path,monkeypatch):
    import json
    monkeypatch.setattr(control,'STATE',tmp_path)
    runs=tmp_path/'tasks/runs';runs.mkdir(parents=True)
    active=runs/'active.json';done=runs/'done.json'
    active.write_text(json.dumps({'id':'a','status':'UNKNOWN','events':[]}))
    done.write_text(json.dumps({'id':'d','status':'SUCCEEDED'}));original=done.read_bytes()
    monkeypatch.setattr(control,'owned_pid',lambda:123)
    monkeypatch.setattr(control,'run',lambda *a,**k:'')
    with pytest.raises(RuntimeError):control.retire_interrupted_runs()
    assert json.loads(active.read_text())['status']=='UNKNOWN'
    monkeypatch.setattr(control,'owned_pid',lambda:None)
    control.retire_interrupted_runs()
    value=json.loads(active.read_text())
    assert value['status']=='FAILED' and value['interrupted_status']=='UNKNOWN'
    assert value['finished_at'] and 'unknown' in value['error'].lower()
    assert done.read_bytes()==original
