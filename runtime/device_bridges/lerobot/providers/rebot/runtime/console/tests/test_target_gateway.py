import sys,copy
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from rebot_tasks.target_gateway import TargetRouter,GatewayError

@pytest.mark.parametrize('message,retries',[
 ('Missing session token. Reload the console.',1),
 ('Cross-origin requests are not allowed.',0),
])
def test_only_expired_backend_session_is_refreshed_once(monkeypatch,message,retries):
 import io,json,urllib.error
 from rebot_tasks.target_gateway import BackendTransport
 calls=[]
 def open_request(request,**kwargs):
  calls.append((request.method,request.full_url,request.get_header('X-rebot-token')))
  if request.full_url.endswith('/api/session'):
   response=io.BytesIO(json.dumps({'token':'new'}).encode());response.headers={'Content-Type':'application/json'};return response
  raise urllib.error.HTTPError(request.full_url,403,'Forbidden',{},io.BytesIO(json.dumps({'error':message}).encode()))
 monkeypatch.setattr('urllib.request.urlopen',open_request)
 client=BackendTransport();client.tokens['isaac']='old'
 with pytest.raises(GatewayError,match=message):client('isaac','POST','/api/runs',{})
 assert len([c for c in calls if c[0]=='POST'])==1+retries
 assert len([c for c in calls if c[0]=='GET'])==retries
 assert all(':8789/' in c[1] for c in calls)

def make_router(tmp):
 calls=[]
 envelope={'task':{'id':'demo','name':'demo'},'revision':9,'archived_at':None,'updated_at':'today'}
 def transport(target,method,path,body=None):
  calls.append((target,method,path,copy.deepcopy(body)))
  if path=='/api/status':return {'backend':{'connected':True,'ready':True,'mode':'planning'},'active_run':None}
  if path=='/api/tasks/demo':return copy.deepcopy(envelope)
  if path=='/api/runs' and method=='POST':return {'id':'run1','task_id':'demo','revision':9,'status':'RUNNING'}
  if path.endswith('/cancel'):return {'id':'run1','status':'CANCELED'}
  return {}
 return TargetRouter(transport,tmp),calls,envelope

def test_isaac_exact_snapshot_then_run_no_physical_mutation(tmp_path):
 r,c,e=make_router(tmp_path)
 result=r.dispatch('isaac','POST','/api/runs',{'task_id':'demo','revision':9,'mode':'planning'})
 assert result['execution_target']=='isaac'
 writes=[x for x in c if x[1]=='POST']
 assert [(x[0],x[2]) for x in writes]==[('isaac','/api/execution-snapshot'),('isaac','/api/runs')]
 assert writes[0][3]==e

def test_stale_revision_cannot_run(tmp_path):
 r,c,e=make_router(tmp_path)
 with pytest.raises(GatewayError):r.dispatch('isaac','POST','/api/runs',{'task_id':'demo','revision':8,'mode':'planning'})
 assert not [x for x in c if x[1]=='POST']

def test_cancel_target_binding_survives_reload(tmp_path):
 r,c,e=make_router(tmp_path);r.dispatch('isaac','POST','/api/runs',{'task_id':'demo','revision':9,'mode':'planning'})
 r=TargetRouter(r.transport,tmp_path)
 with pytest.raises(GatewayError):r.dispatch('physical','POST','/api/runs/run1/cancel',{})
 assert r.dispatch('isaac','POST','/api/runs/run1/cancel',{})['status']=='CANCELED'

def test_target_failure_has_no_fallback(tmp_path):
 r,c,e=make_router(tmp_path);base=r.transport
 def fail(t,m,p,b=None):
  if t=='isaac':raise GatewayError(503,'Isaac offline')
  return base(t,m,p,b)
 r.transport=fail
 with pytest.raises(GatewayError):r.dispatch('isaac','POST','/api/runs',{'task_id':'demo','revision':9,'mode':'planning'})
 assert not [x for x in c if x[1]=='POST']

def test_switch_does_not_change_canonical_task(tmp_path):
 r,c,e=make_router(tmp_path)
 for target in ('physical','isaac'):assert r.dispatch(target,'GET','/api/tasks/demo')==e
 assert [x[0] for x in c]==['physical','physical']

def test_lost_isaac_run_can_reconnect_without_physical_write(tmp_path):
 r,c,e=make_router(tmp_path);r.owners['lost']={'target':'isaac','status':'RUNNING'}
 base=r.transport;reconnections=[]
 def disconnected(t,m,p,b=None):
  if t=='isaac':raise GatewayError(503,'console offline')
  return base(t,m,p,b)
 r.transport=disconnected;r.reconnect=lambda t:reconnections.append(t)
 r.dispatch('isaac','POST','/api/target/reconnect',{})
 assert reconnections==['isaac']
 assert not [x for x in c if x[1]!='GET']

def test_slow_isaac_reconnect_does_not_block_physical_cancel(tmp_path):
 import threading
 r,c,e=make_router(tmp_path);r.owners['physical-run']={'target':'physical','status':'RUNNING'}
 entered=threading.Event();release=threading.Event();finished=threading.Event()
 r.reconnect=lambda t:(entered.set(),release.wait(2))
 thread=threading.Thread(target=lambda:r.dispatch('isaac','POST','/api/target/reconnect',{}));thread.start();assert entered.wait(1)
 cancel=threading.Thread(target=lambda:(r.dispatch('physical','POST','/api/runs/physical-run/cancel',{}),finished.set()))
 cancel.start()
 try:
  assert finished.wait(.3)
  assert r.target_status('isaac')['backend']['environment']=='isaac_sim'
 finally:release.set();thread.join();cancel.join()

def test_reconnect_restores_lost_console_even_with_fresh_physics(monkeypatch):
 import rebot_tasks.target_gateway as gateway
 from unittest.mock import Mock
 execute=Mock();monkeypatch.setattr('subprocess.run',execute)
 def backend(*args):raise GatewayError(503,'console unavailable')
 monkeypatch.setattr(gateway,'BackendTransport',lambda:backend)
 gateway.reconnect_target('isaac')
 assert execute.called

@pytest.mark.parametrize('ready',[False,True])
def test_reconnect_requires_ready_physics_not_only_connected_http(monkeypatch,ready):
 import rebot_tasks.target_gateway as gateway
 operations=[]
 def backend(target,method,path,body=None):
  if method=='GET':return {'backend':{'connected':True,'ready':ready},'active_run':None}
  operations.append((target,path))
 monkeypatch.setattr(gateway,'BackendTransport',lambda:backend)
 monkeypatch.setattr('subprocess.run',lambda args,**kwargs:operations.append(('restart',args)))
 gateway.reconnect_target('isaac')
 if ready:assert operations==[('isaac','/api/mtc/reconnect')]
 else:
  assert len(operations)==1 and operations[0][0]=='restart'
  assert operations[0][1][2]=='restart'
