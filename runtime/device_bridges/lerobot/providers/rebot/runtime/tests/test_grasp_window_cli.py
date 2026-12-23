from pathlib import Path
import json
import signal
from types import SimpleNamespace as NS
import pytest
import grasp_search_cli as cli


def recovery_fixture(tmp_path,monkeypatch):
    out=tmp_path/'search';out.mkdir();work=tmp_path/'work';(work/'rs-observer').mkdir(parents=True)
    monkeypatch.setattr(cli,'OUT',out);monkeypatch.setattr(cli,'WORK',work)
    state={'arm':'right','grasp_backend':'yolo_foundationpose','busy':False,'recovery_required':True,
           'region':{'x':.529,'y':-.016,'yaw':.1,'size':.3}}
    (out/'status.json').write_text(json.dumps(state))
    ready={'timestamp':cli.time.time(),'enabled':True,'gravity_ready':True,'fault':'','hold_requested':False,
           'tracking':{'left':False,'right':False},'feedback_errors':{},'released_sides':[]}
    (work/'rs-observer/hardware-sink-status.json').write_text(json.dumps(ready))
    return out,work,state,ready


def test_recovery_restart_preserves_region_and_waits_for_new_worker(tmp_path,monkeypatch):
    out,work,state,ready=recovery_fixture(tmp_path,monkeypatch);events=[];running=[True]
    monkeypatch.setattr(cli,'process',lambda *a:42 if running[0] else None)
    def kill(pid,sig):
        events.append(('signal',pid,sig));running[0]=False
    monkeypatch.setattr(cli.os,'kill',kill)
    def spawn(name,args):
        events.append(('spawn',name,args))
        (out/'status.json').write_text(json.dumps({**state,'worker_pid':43,'recovery_required':False}))
        return NS(pid=43,poll=lambda:None)
    monkeypatch.setattr(cli,'spawn',spawn)
    cli.restart_search_worker()
    assert events[0]==('signal',42,signal.SIGINT)
    args=events[1][2]
    assert args[args.index('--arm')+1]=='right'
    assert args[args.index('--grasp-backend')+1]=='yolo_foundationpose'
    saved=json.loads(Path(args[args.index('--region')+1]).read_text())
    assert saved['region']==state['region'];assert saved['frame']=='world'
    assert len(events)==2  # No motor command or RViz restart.


@pytest.mark.parametrize('bad',[
 {'enabled':False},{'gravity_ready':False},{'fault':'motor fault'},{'hold_requested':True},
 {'feedback_errors':{'left':'timeout'}},{'tracking':{'left':True,'right':False}},
 {'tracking':{}},{'timestamp':0},{'released_sides':['left']},
])
def test_unrecovered_motor_state_does_not_restart_worker(tmp_path,monkeypatch,bad):
    out,work,state,ready=recovery_fixture(tmp_path,monkeypatch)
    (work/'rs-observer/hardware-sink-status.json').write_text(json.dumps({**ready,**bad}))
    monkeypatch.setattr(cli,'process',lambda *a:42)
    monkeypatch.setattr(cli.os,'kill',lambda *a:pytest.fail('must not stop worker'))
    with pytest.raises(RuntimeError,match='ready/idle'):cli.restart_search_worker()


def test_busy_search_cannot_be_restarted(tmp_path,monkeypatch):
    out,work,state,ready=recovery_fixture(tmp_path,monkeypatch)
    (out/'status.json').write_text(json.dumps({**state,'busy':True}))
    monkeypatch.setattr(cli,'process',lambda *a:42)
    monkeypatch.setattr(cli.os,'kill',lambda *a:pytest.fail('must not stop worker'))
    with pytest.raises(RuntimeError,match='busy'):cli.restart_search_worker()


def process(root,pid,args):
    folder=root/str(pid);folder.mkdir()
    (folder/'cmdline').write_bytes(b'\0'.join(a.encode() for a in args)+b'\0')


def test_launch_started_search_window_is_found_without_pid_file(tmp_path):
    process(tmp_path,12,['/opt/ros/jazzy/lib/rviz2/rviz2','-d','/workspace/config/grasp-search.rviz','--ros-args','-r','__node:=grasp_search_rviz'])
    assert cli.find_rviz_pid(tmp_path)==12


def test_default_window_and_shell_wrapper_are_not_search_window(tmp_path):
    process(tmp_path,2,['rviz2','-d','/workspace/.runtime/planning/planning.rviz'])
    process(tmp_path,3,['bash','-c','rviz2 -d /workspace/config/grasp-search.rviz'])
    assert cli.find_rviz_pid(tmp_path) is None


def test_container_rviz_helpers_import_at_shallow_workspace_path():
    # /workspace has only one parent; host-only ancestor indexing used to crash
    # before either the read-only RViz readiness or stop helper could run.
    source=Path(__file__).parents[1]/'tools/grasp_search_cli.py'
    namespace={'__file__':'/workspace/tools/grasp_search_cli.py','__name__':'container_import'}
    exec(compile(source.read_text(),str(source),'exec'),namespace)
    assert str(namespace['ROOT'])=='/workspace'
    assert callable(namespace['_container_rviz_ready'])
