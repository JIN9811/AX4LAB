"""Lifecycle control flow with external hardware/process boundaries replaced."""
import json
from pathlib import Path
from types import SimpleNamespace
import pytest
import planning
import planning_services as services


class Manager(planning.Manager):
    def __init__(self): self.events=[]
    def check_can(self, owners): pass
    def owners(self): return [123]
    def container_running(self): return True
    def state(self, fresh=False): return dict(enabled=True,released_sides=[],fault='',gravity_ready=True)
    def model_status(self): return dict(valid=True)
    def service(self, op, arm='both'): self.events.append(op)
    def wait_idle(self): self.events.append('idle')
    def rviz(self): self.events.append('ui')
    def reconnect_tracking(self): self.events.append('tracking')
    def wait_auxiliary(self): self.events.append('all ready')
    def stop_auxiliary(self): self.events.append('stop auxiliaries')
    def stop_owner(self, pid): self.events.append('close owner')
    def save_snapshot(self): self.events.append('save HOLD')
    def stop_container(self): self.events.append('close graph')
    def lifecycle_status(self, *a, **kw): pass


def test_reuse_checks_complete_stack_without_reenabling_motor():
    m=Manager();m.start()
    assert m.events==['ready','ui','tracking','all ready']


def test_shutdown_stops_writers_after_hold_before_closing_feedback_graph():
    m=Manager();m.stop()
    assert m.events==['hold','idle','stop auxiliaries','close owner','save HOLD','close graph']


def test_auxiliary_shutdown_failure_retains_motor_hold_and_graph():
    m=Manager()
    def fail():m.events.append('cleanup failed');raise RuntimeError('camera still alive')
    m.stop_auxiliary=fail
    with pytest.raises(RuntimeError,match='camera still alive'):m.stop()
    assert m.events==['hold','idle','cleanup failed']


def test_stop_cleans_auxiliaries_even_without_motor_owner():
    m=Manager();m.owners=lambda:[];m.stop()
    assert m.events==['stop auxiliaries','close graph']


def test_service_failure_does_not_print_full_ready(monkeypatch,tmp_path,capsys):
    m=Manager()
    monkeypatch.setattr(planning,'ROOT',tmp_path)
    monkeypatch.setattr(services,'ensure_services',lambda root:['MTC editor unavailable'])
    m.rviz=lambda: planning.Manager.rviz(m)
    with pytest.raises(RuntimeError,match='MTC editor unavailable'):m.start()
    assert 'Planning ready' not in capsys.readouterr().out


def test_scene_readiness_does_not_accept_old_success_or_missing_objects(tmp_path):
    path=tmp_path/'.runtime/workcell-scene/moveit-status.json';path.parent.mkdir(parents=True)
    path.write_text(json.dumps(dict(timestamp=10,state='connected',revision=4,source_revision=4,objects=['printer'])))
    assert services.scene_problem(tmp_path,now=20)=='Workcell scene status is stale'
    path.write_text(json.dumps(dict(timestamp=20,state='pending',message='Applying printer beds')))
    assert 'Applying printer beds' in services.scene_problem(tmp_path,now=20)
    path.write_text(json.dumps(dict(timestamp=20,state='connected',revision=4,source_revision=4,objects=['printer'])))
    assert services.scene_problem(tmp_path,now=20) is None


def test_ownership_survives_repeated_start_and_external_replacement(tmp_path,monkeypatch):
    identities={'scene':None,'gateway':None}
    monkeypatch.setattr(services,'service_identity',lambda root,name:identities[name])
    monkeypatch.setattr(services,'scene_running',lambda:identities['scene'] is not None)
    def run(*a,**k):identities['scene']={'pid':201,'start':30};return SimpleNamespace(stdout='ready')
    def editor(**kw):
        identities['gateway']={'pid':202,'start':40};return dict(gateway_started=True)
    monkeypatch.setattr(services.subprocess,'run',run)
    monkeypatch.setattr(services,'scene_started_here',lambda identity,token:identity is not None)
    monkeypatch.setattr(services,'ensure_editor_running',editor)
    assert services.ensure_services(tmp_path)==[]
    assert services.ensure_services(tmp_path)==[]
    state=services.read_state(tmp_path)
    assert state['owned']=={'scene':{'pid':201,'start':30},'gateway':{'pid':202,'start':40}}
    identities['scene']={'pid':201,'start':99}
    assert services.ensure_services(tmp_path)==[]
    assert 'scene' not in services.read_state(tmp_path)['owned']


def test_cleanup_preserves_external_shared_services_and_attempts_all_closes(tmp_path,monkeypatch):
    calls=[]
    monkeypatch.setattr(services,'service_identity',lambda *a: {'pid':2,'start':5})
    monkeypatch.setattr(services,'stop_editor',lambda:calls.append('editor'),raising=False)
    monkeypatch.setattr(services,'stop_search',lambda:calls.append('search'),raising=False)
    monkeypatch.setattr(services,'stop_browser',lambda:calls.append('browser'),raising=False)
    monkeypatch.setattr(services,'stop_operator',lambda:calls.append('operator'),raising=False)
    monkeypatch.setattr(services,'stop_gateway',lambda:pytest.fail('external gateway stopped'),raising=False)
    monkeypatch.setattr(services,'stop_scene',lambda *a:pytest.fail('external scene stopped'),raising=False)
    assert services.stop_services(tmp_path)==[]
    assert calls==['editor','search','browser','operator']


def test_partial_cleanup_retries_and_keeps_owned_service_identity(tmp_path,monkeypatch):
    services.update_state(tmp_path,owned={'scene':{'pid':2,'start':5},'gateway':{'pid':3,'start':6}})
    monkeypatch.setattr(services,'service_identity',lambda root,name: {'scene':{'pid':2,'start':5},'gateway':{'pid':3,'start':6}}[name])
    calls=[]
    for name in ['stop_editor','stop_search','stop_browser','stop_operator']:
        monkeypatch.setattr(services,name,lambda:calls.append('closed'),raising=False)
    monkeypatch.setattr(services,'stop_gateway',lambda:calls.append('gateway'),raising=False)
    def fail(*a):raise RuntimeError('scene did not exit')
    monkeypatch.setattr(services,'stop_scene',fail,raising=False)
    errors=services.stop_services(tmp_path)
    assert len(errors)==1 and 'scene did not exit' in errors[0]
    assert calls==['closed','closed','closed','closed','gateway']
    assert services.read_state(tmp_path)['owned']=={'scene':{'pid':2,'start':5}}


def test_scene_retained_geometry_still_waits_for_bridge_and_utm(tmp_path):
    path=tmp_path/'.runtime/workcell-scene/moveit-status.json';path.parent.mkdir(parents=True)
    state=dict(timestamp=20,revision=4,source_revision=4,objects=['printer'])
    for phase,message in [('disconnected','Scene source unavailable'),('pending','Waiting for utm')]:
        path.write_text(json.dumps(dict(state,state=phase,message=message)))
        assert services.scene_problem(tmp_path,now=20)==message
    path.write_text(json.dumps(dict(state,state='pending',message='Applying printer beds')))
    assert services.scene_problem(tmp_path,now=20) is None


def test_gateway_json_identity_is_leased_and_pid_reuse_rejected(tmp_path,monkeypatch):
    root=tmp_path/'workspace';(root/'console').mkdir(parents=True)
    state=root/'.runtime/target-gateway';state.mkdir(parents=True)
    proc=tmp_path/'proc';folder=proc/'201';folder.mkdir(parents=True)
    (folder/'cwd').symlink_to(root/'console',target_is_directory=True)
    (folder/'cmdline').write_bytes(b'python3\0-m\0rebot_tasks.target_gateway\0')
    fields=['S']+['0']*18+['300']
    (folder/'stat').write_text('201 (python3) '+' '.join(fields))
    (state/'pid').write_text(json.dumps(dict(pid=201,start_time='300',workspace=str(root))))
    monkeypatch.setattr(services,'PROC',proc,raising=False)
    assert services.service_identity(root,'gateway')==dict(pid=201,start=300)
    fields[-1]='301';(folder/'stat').write_text('201 (python3) '+' '.join(fields))
    assert services.service_identity(root,'gateway') is None


def test_model_refresh_keeps_console_browser_and_shared_services(tmp_path,monkeypatch):
    calls=[]
    services.update_state(tmp_path,owned={'scene':{'pid':2,'start':5}})
    for name in ['stop_editor','stop_browser','stop_operator','stop_gateway','stop_scene']:
        monkeypatch.setattr(services,name,lambda *a:pytest.fail('Live companion stopped during model refresh'))
    monkeypatch.setattr(services,'stop_search',lambda:calls.append('search'))
    assert services.stop_services(tmp_path,model_refresh=True)==[]
    assert calls==['search']
    assert 'scene' in services.read_state(tmp_path)['owned']


def test_concurrent_shared_gateway_is_not_claimed(tmp_path,monkeypatch):
    identities={'scene':None,'gateway':None}
    monkeypatch.setattr(services,'service_identity',lambda root,name:identities[name])
    monkeypatch.setattr(services,'scene_running',lambda:True)
    def reuse(**kw):
        identities['gateway']={'pid':3,'start':5}
        return dict(gateway_started=False)
    monkeypatch.setattr(services,'ensure_editor_running',reuse)
    assert services.ensure_services(tmp_path)==[]
    assert services.read_state(tmp_path)['owned']=={}
