import copy, json, unittest, tempfile
from pathlib import Path
from unittest.mock import Mock
from rebot_tasks.runs import RunController
from rebot_tasks.store import Conflict
from rebot_tasks.scene_review import eligible
class ReviewedObservation(unittest.TestCase):
    def setUp(self):
        from rebot_tasks.model import to_xml
        from hashlib import sha256
        task=json.loads((Path(__file__).resolve().parents[1]/'examples/printer-scale-utm-left.json').read_text())
        self.doc={'revision':1,'task':task}
        self.run={'error': 'pick: Planning scene request timed out',
         'events': [{'message': 'Planning and native MTC execution',
                     'node_id': '',
                     'seq': 1,
                     'status': 'RUNNING',
                     'time': '2026-01-01T00:00:01Z'},
                    {'message': '',
                     'node_id': 'printer-flow',
                     'seq': 2,
                     'status': 'RUNNING',
                     'time': '2026-01-01T00:00:01Z'},
                    {'message': '',
                     'node_id': 'pick',
                     'seq': 3,
                     'status': 'RUNNING',
                     'time': '2026-01-01T00:00:01Z'},
                    {'message': 'Planning scene request timed out',
                     'node_id': 'pick',
                     'seq': 4,
                     'status': 'FAILURE',
                     'time': '2026-01-01T00:00:01Z'},
                    {'message': '',
                     'node_id': 'pick',
                     'seq': 5,
                     'status': 'FAILURE',
                     'time': '2026-01-01T00:00:01Z'},
                    {'message': '', 'node_id': 'pick', 'seq': 6, 'status': 'IDLE', 'time': '2026-01-01T00:00:01Z'},
                    {'message': '',
                     'node_id': 'printer-flow',
                     'seq': 7,
                     'status': 'FAILURE',
                     'time': '2026-01-01T00:00:01Z'},
                    {'message': '',
                     'node_id': 'printer-flow',
                     'seq': 8,
                     'status': 'IDLE',
                     'time': '2026-01-01T00:00:01Z'},
                    {'message': 'pick: Planning scene request timed out',
                     'node_id': '',
                     'seq': 9,
                     'status': 'FAILURE',
                     'time': '2026-01-01T00:00:01Z'}],
         'finished_at': '2026-01-01T00:00:06Z',
         'id': 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',
         'message': 'pick: Planning scene request timed out',
         'mode': 'planning',
         'node_states': {'pick': 'FAILURE', 'printer-flow': 'FAILURE'},
         'pause_revision': 0,
         'pause_state': 'RUNNING',
         'plan_only': False,
         'revision': 1,
         'started_at': '2026-01-01T00:00:00Z',
         'status': 'FAILED',
         'task_id': 'printer-scale-utm-left'}
        self.run.update(snapshot=copy.deepcopy(task),
                        xml_sha256=sha256(to_xml(task,execution_revision=1).encode()).hexdigest(),
                        research=dict(run_id='run',experiment_id='exp',specimen_id='sample',
                                      target='physical',print_job_id='job',loop_id='loop-0'))
        self.dir=tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.store=Mock(path=Path(self.dir.name))
        self.store.get.return_value=self.doc
        self.rt=Mock()
        self.rt.teaching_status.return_value={'recording':False}
        self.rt.health.return_value=dict(ready=True,busy=False,connected=True,mode='planning',recovery_required=False,execution_recovery={'state':'ready'})
        self.ctrl=RunController(self.store,self.rt)
        self.ctrl.runs[self.run['id']]=self.run
        self.args=(self.run['task_id'],self.run['revision'],'planning',self.run['research'])
        self.grant={'source':self.run['id'],'approval':'f'*32,'operator_confirmed':True}
    def test_exact_archive(self):
        self.assertTrue(eligible(self.run))
        self.assertTrue(self.ctrl.get(self.run['id'])['scene_retry_eligible'])
        self.assertEqual(self.ctrl.start(*self.args)['id'], self.run['id'])
        self.rt.start.assert_not_called()
        r=self.ctrl.start(*self.args,scene_retry=self.grant)
        self.assertEqual(r['retry_of'],self.run['id'])
        self.assertNotEqual(r['id'],self.run['id'])
        self.assertEqual(r['research'],self.run['research'])
        self.assertEqual(r['xml_sha256'],self.run['xml_sha256'])
        self.assertEqual(self.ctrl.start(*self.args,scene_retry=self.grant)['id'],r['id'])
        self.assertEqual(self.ctrl.start(*self.args)['id'],r['id'])
        self.rt.start.assert_called_once()
    def test_wrong_context(self):
        for x in ['attachment','busy','recovery_required']:
            self.rt.health.return_value[x]=True
            with self.assertRaises(Conflict): self.ctrl.start(*self.args,scene_retry=self.grant)
            self.rt.health.return_value[x]=False
        for x in ({},{'source':'123'},dict(self.grant,operator_confirmed=False),dict(self.grant,source='0'*32)):
            with self.assertRaises(Conflict): self.ctrl.start(*self.args,scene_retry=x)
        self.doc['task']['root']['children'][0]['params']['velocity']=.11
        with self.assertRaises(Conflict): self.ctrl.start(*self.args,scene_retry=self.grant)
        self.rt.start.assert_not_called()
    def test_ambiguous(self):
        original=self.run
        for change in (dict(events=[]),dict(events=original['events'][1:]),dict(attachment='payload'),
            dict(events=original['events']+original['events'][:1]), dict(pause_revision=1),
            dict(status='UNKNOWN'),dict(status='SUCCEEDED'),dict(status='CANCELED'),dict(node_states={'pick':'SUCCESS'}),
            dict(measurements={'weight_g':0}),dict(error='pick: Planning scene request timed out again'),
            dict(plan_only=True),dict(retry_of='foo'),dict(message=''),dict(xml_sha256='x'),dict(snapshot={})):
            with self.subTest(change=change.keys()):
                r=copy.deepcopy(original);r.update(change)
                self.assertFalse(eligible(r))
                self.ctrl.runs[original['id']]=r
                with self.assertRaises(Conflict): self.ctrl.start(*self.args,scene_retry=self.grant)
        self.rt.start.assert_not_called()
