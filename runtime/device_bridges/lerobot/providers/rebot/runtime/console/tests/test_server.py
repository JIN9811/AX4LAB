import http.client,json,tempfile,threading,unittest
from pathlib import Path
from rebot_tasks.server import make_server
from rebot_tasks.store import TaskStore
from rebot_tasks.runs import RunController
from test_runs import Runtime
from test_model import task

class ServerTests(unittest.TestCase):
    def test_mtc_recovery_status_is_read_only_and_shared_with_backend_health(self):
        diagnosis={'state':'hold','recoverable':True,'message':'HOLD: 현재 자세에서 복구 가능'}
        health=self.rt.health
        self.rt.health=lambda:{**health(),'execution_recovery':diagnosis}
        self.rt.recover_mtc=lambda:self.fail('GET must not dispatch recovery')
        code,result=self.req('GET','/api/mtc/recovery')
        self.assertEqual(code,200)
        self.assertEqual({k:result[k] for k in diagnosis},diagnosis)
        self.assertEqual(result['recovery_api'],{'method':'POST','path':'/api/mtc/recover','body':{}})
        self.assertEqual(self.req('GET','/api/status')[1]['backend']['execution_recovery'],diagnosis)
        self.assertIsNone(self.runs.current())
        from rebot_tasks.client import ConnectorClient
        client=ConnectorClient(f'http://127.0.0.1:{self.port}')
        self.assertEqual(client.mtc_recovery_status()['state'],'hold')
        self.runs.current=lambda:{'status':'RUNNING'}
        value=self.req('GET','/api/mtc/recovery')[1]
        self.assertEqual(value['state'],'busy');self.assertFalse(value['recoverable'])

    def test_specimen_reset_requires_token_empty_body_and_idle_task(self):
        calls=[]
        self.rt.reset_specimen=lambda:(calls.append('reset') or {'cleared':True,'motion_executed':False})
        path='/api/grasp/specimen/reset';headers={'X-Rebot-Token':self.token()}
        self.assertEqual(self.req('POST',path,{})[0],403)
        self.assertEqual(self.req('POST',path,{'move':True},headers)[0],400)
        code,result=self.req('POST',path,{},headers)
        self.assertEqual(code,200);self.assertTrue(result['cleared']);self.assertFalse(result['motion_executed'])
        self.runs.current=lambda:{'status':'RUNNING'}
        self.assertEqual(self.req('POST',path,{},headers)[0],409)
        self.assertEqual(calls,['reset'])

    def test_mtc_recover_uses_shared_api_and_never_starts_a_task(self):
        calls=[]
        self.rt.recover_mtc=lambda:(calls.append('recover') or {'motion_executed':False})
        path='/api/mtc/recover';headers={'X-Rebot-Token':self.token()}
        self.assertEqual(self.req('POST',path,{})[0],403)
        self.assertEqual(self.req('POST',path,{'execute':True},headers)[0],400)
        code,result=self.req('POST',path,{},headers)
        self.assertEqual(code,200);self.assertFalse(result['recovery']['motion_executed'])
        self.assertEqual(calls,['recover']);self.assertIsNone(result['active_run'])
        self.runs.current=lambda:{'status':'RUNNING'}
        self.assertEqual(self.req('POST',path,{},headers)[0],409)
        self.assertEqual(calls,['recover'])

    def test_idle_controller_recovery_runs_without_http_polling(self):
        calls = []
        done = threading.Event()
        def recover():
            calls.append('feedback')
            done.set()
        self.rt.recover_idle_feedback = recover
        self.rt.idle_feedback_due = lambda: not done.is_set()
        self.assertTrue(done.wait(2.))
        self.assertIsNone(self.runs.current())
        self.assertEqual(calls, ['feedback'])

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.store=TaskStore(Path(self.tmp.name));self.rt=Runtime();self.rt.states=lambda:{'states':[],'available':True,'message':''};self.runs=RunController(self.store,self.rt)
        self.s=make_server(('127.0.0.1',0),self.store,self.runs,self.rt,Path(self.tmp.name));self.t=threading.Thread(target=self.s.serve_forever,daemon=True);self.t.start();self.port=self.s.server_address[1]
    def tearDown(self):self.s.shutdown();self.s.server_close();self.t.join();self.tmp.cleanup()
    def req(self,method,path,body=None,headers=None):
        c=http.client.HTTPConnection('127.0.0.1',self.port);payload=json.dumps(body) if body is not None else None;c.request(method,path,payload,headers or {});r=c.getresponse();data=r.read();c.close();return r.status,json.loads(data) if data else None
    def token(self):return self.req('GET','/api/session')[1]['token']
    def test_mutations_require_token_and_same_origin(self):
        d={'task':task(),'revision':None}
        self.assertEqual(self.req('PUT','/api/tasks/demo',d)[0],403)
        self.assertEqual(self.req('PUT','/api/tasks/demo',d,{'X-Rebot-Token':self.token(),'Origin':'https://evil.example'})[0],403)
        self.assertEqual(self.req('PUT','/api/tasks/demo',d,{'X-Rebot-Token':self.token()})[0],200)
    def test_invalid_payload_unknown_routes_and_revision_conflict(self):
        h={'X-Rebot-Token':self.token()}
        self.assertEqual(self.req('PUT','/api/tasks/demo',{'task':task(),'revision':None},h)[0],200)
        self.assertEqual(self.req('PUT','/api/tasks/demo',{'task':task(),'revision':None},h)[0],409)
        self.assertEqual(self.req('POST','/api/runs',{'task_id':'demo','revision':1},h)[0],400)
        self.assertEqual(self.req('GET','/api/nope')[0],404)
        self.assertEqual(self.req('GET','/api/status',headers={'Host':'evil.example'})[0],403)
    def test_api_dispatch_and_cancel_wait_for_backend(self):
        h={'X-Rebot-Token':self.token()};self.req('PUT','/api/tasks/demo',{'task':task(),'revision':None},h)
        code,run=self.req('POST','/api/runs',{'task_id':'demo','revision':1,'mode':'simulation'},h);self.assertEqual(code,200);self.assertEqual(run['status'],'STARTING')
        self.rt.accepted(True,'');self.assertEqual(self.req('POST','/api/runs/'+run['id']+'/cancel',{},h)[1]['status'],'CANCELING')
        self.rt.done('CANCELED','');self.assertEqual(self.req('GET','/api/status')[1]['active_run'],None)

    def test_mtc_retry_requires_token_and_idle_runtime(self):
        managed = []
        self.s.shutdown(); self.s.server_close(); self.t.join()
        self.rt.can_restart_bt = lambda: True
        disconnected = {'connected': False, 'mode': 'simulation'}
        healthy = self.rt.health
        self.rt.health = lambda: disconnected
        def restart():
            managed.append('restart')
            self.rt.health = healthy
        self.s = make_server(('127.0.0.1', 0), self.store, self.runs, self.rt,
                             Path(self.tmp.name), restart_bt=restart)
        self.port = self.s.server_address[1]
        self.t = threading.Thread(target=self.s.serve_forever, daemon=True); self.t.start()
        route = '/api/mtc/reconnect'
        headers = {'X-Rebot-Token': self.token()}
        self.assertEqual(self.req('POST', route, {})[0], 403)
        self.assertEqual(self.req('POST', route, {'run': 'demo'}, headers)[0], 400)
        self.rt.can_restart_bt = lambda: False
        self.assertEqual(self.req('POST', route, {}, headers)[0], 409)
        self.rt.can_restart_bt = lambda: True
        self.assertEqual(self.req('POST', route, {}, headers)[1]['backend']['connected'], True)
        self.assertEqual(self.req('POST', route, {}, headers)[0], 200)
        self.assertEqual(managed, ['restart'])
        self.assertFalse(hasattr(self.rt, 'args'))

    def test_camera_status_and_configuration(self):
        route = '/api/grasp/cameras'
        changes = []
        snapshot = {'available': True, 'cameras': {'d405_left': {'mode': 'auto', 'state': 'standby'}}}
        self.rt.camera_status = lambda: snapshot
        self.rt.configure_camera = lambda camera, mode: changes.append((camera, mode)) or snapshot
        self.assertEqual(self.req('GET', route), (200, snapshot))
        headers = {'X-Rebot-Token': self.token()}
        self.assertEqual(self.req('PATCH', route + '/d405_left', {'mode': 'connected'})[0], 403)
        self.assertEqual(self.req('PATCH', route + '/d555', {'mode': 'auto'}, headers)[0], 400)
        self.assertEqual(self.req('PATCH', route + '/unknown', {'mode': 'disabled'}, headers)[0], 404)
        self.assertEqual(self.req('PATCH', route + '/d405_left', {'mode': 'connected'}, headers), (200, snapshot))
        self.assertEqual(changes, [('d405_left', 'connected')])

    def test_pause_and_resume_apply_to_the_accepted_run(self):
        self.store.save('demo', task(), None)
        run = self.runs.start('demo', 1, 'simulation')
        self.rt.accepted(True, '')
        base = '/api/runs/' + run['id']
        headers = {'X-Rebot-Token': self.token()}
        self.rt.set_paused = lambda _, paused: {'pause_state': 'PAUSED' if paused else 'RUNNING',
                                                'pause_revision': 1 if paused else 2}
        self.assertEqual(self.req('POST', base + '/pause', {})[0], 403)
        self.assertEqual(self.req('POST', base + '/pause', {'extra': True}, headers)[0], 400)
        self.assertEqual(self.req('POST', base + '/pause', {}, headers)[1]['pause_state'], 'PAUSED')
        self.assertEqual(self.req('POST', base + '/resume', {}, headers)[1]['pause_state'], 'RUNNING')

    def test_recordings_are_read_only_metadata_from_runtime(self):
        listing={'trajectories':[{'id':'recording_01','name':'집게 포함','arm':'both','duration_s':4.,'samples':201}],
                 'available':True,'message':''}
        self.rt.trajectories=lambda:listing
        self.assertEqual(self.req('GET','/api/trajectories'),(200,listing))
        self.assertEqual(self.req('POST','/api/trajectories',{}, {'X-Rebot-Token':self.token()})[0],404)
        self.rt.trajectories=lambda:{'trajectories':[],'available':False,'message':'Recorder not connected'}
        self.assertFalse(self.req('GET','/api/trajectories')[1]['available'])

    def test_connector_and_teaching_are_independent_of_rviz(self):
        calls=[]
        self.rt.connector=lambda:{'api_version':1,'id':'another_environment','capabilities':{'pose_capture':True,'trajectory_recording':True}}
        self.rt.teaching_status=lambda:{'available':True,'recording':False}
        self.rt.save_pose=lambda name,arm:calls.append(('pose',name,arm)) or {'success':True,'message':name}
        self.rt.record_trajectory=lambda action,name='',arm='':calls.append((action,name,arm)) or {'success':True,'message':action}
        self.assertEqual(self.req('GET','/api/connector')[1]['id'],'another_environment')
        self.assertTrue(self.req('GET','/api/teaching/status')[1]['available'])
        h={'X-Rebot-Token':self.token()}
        self.assertEqual(self.req('POST','/api/teaching/pose',{'name':'닫힘_포즈','arm':'both'},h)[0],200)
        self.assertEqual(self.req('POST','/api/teaching/trajectory',{'action':'start','name':'테스트','arm':'left'},h)[0],200)
        self.assertEqual(self.req('POST','/api/teaching/trajectory',{'action':'stop'},h)[0],200)
        self.assertEqual(calls,[('pose','닫힘_포즈','both'),('start','테스트','left'),('stop','','')])
        self.assertEqual(self.req('POST','/api/teaching/pose',{'name':'../bad','arm':'both'},h)[0],400)
        self.assertEqual(self.req('POST','/api/teaching/trajectory',{'action':'stop','shell':'x'},h)[0],400)
        self.assertEqual(len(calls),3)
