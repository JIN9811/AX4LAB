from types import SimpleNamespace
import planning_operator as operator

def test_stop_only_workspace_operator_and_confirm_exit(monkeypatch):
 calls=[]
 def run(args,**kwargs):
  calls.append(args)
  return SimpleNamespace(returncode=0 if len(calls)==1 else 3 if 'is-active' in args else 0,stdout='')
 monkeypatch.setattr(operator.subprocess,'run',run)
 operator.stop()
 assert calls[0][:4]==['systemctl','--user','is-active','--quiet']
 assert calls[1][:3]==['systemctl','--user','stop']
 assert all('rebot-planning-operator-' in args[-1] for args in calls)

def test_stop_already_stopped_operator_is_idempotent(monkeypatch):
 calls=[]
 monkeypatch.setattr(operator.subprocess,'run',lambda args,**kw:calls.append(args) or SimpleNamespace(returncode=3,stdout=''))
 operator.stop()
 assert len(calls)==1


def test_start_waits_for_operator_ros_service_on_reuse(monkeypatch):
 calls=[]
 monkeypatch.setattr(operator.subprocess,'run',lambda args,**kw:calls.append(args) or SimpleNamespace(returncode=0,stdout=''))
 monkeypatch.setattr(operator.planning,'run',lambda args,**kw:calls.append(args) or '{}')
 monkeypatch.setattr(operator.planning,'ros_command',lambda args:args)
 operator.start()
 assert str(calls[-1][-1])=='operator-ready'
