"""No motor access: catch inference starting while the arm remains extended."""
from pathlib import Path
from types import SimpleNamespace as NS
import pytest
from grasp_search import Search


def node(tmp_path, fail_home=False):
    events=[]
    def home():
        events.append('home')
        if fail_home: raise RuntimeError('Home planning rejected')
    n=NS(a=NS(runtime=tmp_path, status=tmp_path/'status'),run_dir=tmp_path,side='right',
         clear_candidates=lambda:None,subprocess=lambda *a:events.append('camera'),
         publish_capture=lambda f:events.append('cloud'),return_scan_home=home,
         add_capture=lambda *a:events.append('inference'),infer_fused=lambda:events.append('candidates'))
    return n,events


def test_scan_publishes_capture_and_returns_home_before_inference(tmp_path):
    n,events=node(tmp_path)
    Search.capture(n,0,return_home=True)
    assert events==['camera','cloud','home','inference','candidates']


def test_failed_home_never_starts_expensive_inference(tmp_path):
    n,events=node(tmp_path,True)
    with pytest.raises(RuntimeError,match='Home planning'):Search.capture(n,0,return_home=True)
    assert events==['camera','cloud','home']


def test_explicit_camera_only_remains_no_motion(tmp_path):
    n,events=node(tmp_path)
    Search.capture(n,0)
    assert 'home' not in events


def test_camera_failure_still_attempts_home_before_propagating(tmp_path):
    n,events=node(tmp_path)
    def failed(*a):events.append('camera');raise RuntimeError('Camera failed')
    n.subprocess=failed
    with pytest.raises(RuntimeError,match='Camera failed'):Search.capture(n,0,return_home=True)
    assert events==['camera','home']


def test_deferred_multi_view_capture_does_not_run_inference(tmp_path):
    n,events=node(tmp_path)
    folder=Search.capture(n,0,infer=False,defer_analysis=True)
    assert folder==tmp_path/'view-0' and events==['camera','cloud']


def test_home_uses_only_scanning_arm_with_zero_goal_and_checked_movegroup(monkeypatch):
    import threading,home_motion
    sent=[]
    monkeypatch.setattr(home_motion,'execute',lambda node,request,unchanged,side:sent.append(request))
    q={'left_joint1':.3,'right_joint1':.5}
    n=NS(stop_event=threading.Event(),moving=False,side='right',other='left',state=lambda ready:({},q),
         settle=lambda other:None,publish=lambda:None,log=lambda *a,**k:None)
    Search.return_scan_home(n)
    goal=sent[0];assert goal.group_name=='right_arm' and goal.pipeline_id=='ompl'
    joints=goal.goal_constraints[0].joint_constraints
    assert [j.joint_name for j in joints]==[f'right_joint{i}' for i in range(1,7)]
    assert all(j.position==0. for j in joints)
    assert joints[1].tolerance_below==joints[2].tolerance_below==0.


def test_stop_never_starts_an_automatic_home():
    import threading
    stop=threading.Event();stop.set()
    n=NS(stop_event=stop)
    with pytest.raises(RuntimeError,match='Canceled'):Search.return_scan_home(n)


@pytest.mark.parametrize('problem',['fault','stale','hold','tracking','moving'])
def test_automatic_home_never_commands_an_unready_owner(tmp_path,monkeypatch,problem):
    import json,time,threading,scan_motion
    sent=[]
    monkeypatch.setattr(scan_motion,'execute',lambda *a,**k:sent.append(k))
    s=dict(timestamp=time.time(),side_schema='operator_left_right_v2',
           raw={'left':[0.]*7,'right':[0.]*7},enabled=True,gravity_ready=True,
           fault='',hold_requested=False,tracking={'left':False,'right':False})
    if problem=='fault':s['fault']='motor 2 fault'
    if problem=='stale':s['timestamp']-=5
    if problem=='hold':s['hold_requested']=True
    if problem=='tracking':s['tracking']['right']=True
    path=tmp_path/'status.json';path.write_text(json.dumps(s))
    n=NS(a=NS(status=path),stop_event=threading.Event(),moving=problem=='moving',side='right',other='left')
    n.state=lambda ready:Search.state(n,ready)
    with pytest.raises(RuntimeError):Search.return_scan_home(n)
    assert sent==[]
