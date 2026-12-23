import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
import pytest

spec=importlib.util.spec_from_file_location('join_manager',Path(__file__).parents[1]/'tools/planning.py')
p=importlib.util.module_from_spec(spec)
spec.loader.exec_module(p)


@pytest.mark.parametrize("case",["ok","stopped","wrong_pid","healthy","no_container","existing","changed","fault_changed","busy","stale","started","wrong_pair","read_error"])
def test_only_reconnect_faulted_owner(case,tmp_path,monkeypatch):
    m=p.Manager()
    sides=('left','right')
    pair=dict(left="L",right="R")
    old=dict(pid=99999991,controller_running=False,planning_support=True,hold_requested=True,
             manual_enable=True,side_schema=p.rs_can.identity.SIDE_SCHEMA,adapter_serials=pair,
             local_trajectory=False,local_trajectories={},raw={},tracking=dict.fromkeys(sides,False),
             feedback_errors=dict.fromkeys(sides,"gone"),teaching={k:dict(phase="HOLD") for k in sides},
             recovery=dict(busy=False,phase="IDLE"),fault="communication",side_errors=dict.fromkeys(sides,"gone"))
    if case=="busy":old["tracking"]['left']=True
    if case=="healthy":old['fault']=""
    if case=="wrong_pair":old["adapter_serials"]={}
    if case=="stale":old['controller_running']=True
    state=dict(fault=old["fault"],side_errors=old["side_errors"],side_schema=old["side_schema"],
               motor_recovery=dict(incident=None,status=dict(busy=False,phase="IDLE")))
    if case=="fault_changed":state["fault"]="unrelated"
    (tmp_path/'motor-control-state.json').write_text(json.dumps(state))
    monkeypatch.setattr(p,"RUNTIME",tmp_path)
    monkeypatch.setattr(p,"LOG",tmp_path/"log")
    monkeypatch.setattr(p.rs_can,"status",lambda *a,**kw:dict(ready=True,pair=pair))
    commands=[]
    def spawn(cmd,**kwargs):
        commands.append(cmd)
        return SimpleNamespace(pid=8888,poll=lambda:None)
    monkeypatch.setattr(p.subprocess,'Popen',spawn)
    monkeypatch.setattr(p,'ros_command',lambda cmd:cmd)
    monkeypatch.setattr(p,'run',lambda *a:pytest.fail('Unexpected subprocess'))
    m.container_running=lambda:case!="no_container"
    m.owners=lambda:[8888] if commands or case=="existing" else []
    fresh=dict(old,controller_running=True,pid=8888,enabled=case=="started",feedback_errors={},
               raw=dict.fromkeys(sides,[0.0]*7),startup_reset_result='')
    if case=="read_error":fresh['feedback_errors']={"right":"lost"}
    m.state=lambda:dict(fresh,timestamp=p.time.time()) if commands else old
    def guard():
        if case=="stopped":raise ValueError('stopped')
        if case=="changed":old["pid"]+=1
    def action():
        return m.reconnect_feedback(99999992 if case=="wrong_pid" else 99999991,guard)
    if case in ("ok","read_error"):
        result=action()
        assert result['pid']==8888 and bool(result['feedback_errors'])==(case=="read_error")
        assert result['fault']==old['fault'] and result['enabled'] is False and result['hold_requested'] is True
        assert result['feedback_errors']==({"right":"lost"} if case=="read_error" else {})
    else:
        with pytest.raises((ValueError,RuntimeError)):action()
    assert len(commands)==int(case in {"ok","started","read_error"})
    for cmd in commands:
        assert '--manual-enable' in cmd and '--startup-reset-if-off' not in cmd
        assert '--command' not in cmd and '--reconnect-fault' in cmd
