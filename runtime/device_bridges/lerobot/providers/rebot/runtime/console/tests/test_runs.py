import tempfile,unittest
from pathlib import Path
import xml.etree.ElementTree as ET
from rebot_tasks.store import TaskStore,Conflict
from rebot_tasks.runs import RunController
from test_model import task

class Runtime:
    def teaching_status(self):return {'available':False,'recording':False}
    def health(self):return {'connected':True,'ready':True,'mode':'simulation','message':''}
    def start(self,run_id,task_id,xml,event,done,accepted):self.args=(run_id,xml);self.event=event;self.done=done;self.accepted=accepted
    def cancel(self,run_id):self.canceled=run_id
class RunsTests(unittest.TestCase):
    def test_empty_hand_run_binds_to_displayed_attachment_before_start(self):
        self.store.save('demo',task(dict(id='pick',type='MtcTransfer',label='Pick',children=[],
            params=dict(arm='left',source='table',destination='utm_platen',operation='run'))),1)
        self.assertEqual(self.store.list()[0]['pick_arm'],'left')
        self.assertTrue(self.store.list()[0]['resets_specimen'])
        token='left_tcp:'+'a'*64
        self.rt.health=lambda:dict(connected=True,ready=True,mode='planning',attachment=token)
        calls=[]
        def prepare(value):
            self.assertFalse(hasattr(self.rt,'args'))
            calls.append(value)
        self.rt.prepare_pick=prepare
        for stale in (True,'',token+'0',token.replace('left','right')):
            with self.assertRaises(Conflict):
                self.c.start('demo',2,'planning',empty_pick=stale)
        self.assertEqual(calls,[])
        self.assertEqual(self.c.start('demo',2,'planning',empty_pick=token)['status'],'STARTING')
        self.assertEqual(calls,[token])
        self.assertTrue(hasattr(self.rt,'args'))

    def test_empty_hand_override_cannot_start_non_pick(self):
        token='left_tcp:'+'a'*64
        self.rt.health=lambda:dict(connected=True,ready=True,mode='planning',attachment=token)
        with self.assertRaises(Conflict):
            self.c.start('demo',1,'planning',empty_pick=token)
        self.assertFalse(hasattr(self.rt,'args'))

    def test_previous_load_blocks_before_observation_not_mid_run(self):
        observation={'id':'view','type':'MoveTo','label':'Observe','children':[],
                     'params':dict(group='left_arm',state='HOME',velocity=.1,acceleration=.1)}
        pickup={'id':'fresh','type':'MtcTransfer','label':'Transfer','children':[],
                'params':dict(arm='left',source='table',destination='utm_platen',operation='run')}
        doc=task({'id':'seq','type':'Sequence','params':{},'label':'Run','children':[observation,pickup]})
        self.store.save('demo',doc,1)
        self.rt.health=lambda:dict(connected=True,ready=True,mode='planning')
        def holding():raise Conflict('Not released')
        self.rt.prepare_pick=holding
        with self.assertRaisesRegex(Conflict,'Not released'):self.c.start('demo',2,'planning')
        self.assertFalse(hasattr(self.rt,'args'))
        self.assertIsNone(self.c.current())
        prepared=[]
        self.rt.prepare_pick=lambda:prepared.append('reset')
        run=self.c.start('demo',2,'planning')
        self.assertEqual(run['status'],'STARTING')
        self.assertEqual(prepared,['reset'])
        self.assertEqual([e['message'] for e in run['events']],['Task specimen reset before pickup.'])
        self.assertEqual(run['node_states'],{})

    def test_held_or_plan_only_does_not_begin_a_new_specimen(self):
        self.rt.health=lambda:dict(connected=True,ready=True,plan_ready=True,mode='planning')
        self.rt.prepare_pick=lambda:self.fail('would discard the previous specimen')
        for revision,node in enumerate([
                dict(type='MoveTo',params=dict(group='left_arm',state='TR',velocity=.1,acceleration=.1,
                                               payload='specimen',gripper_mode='preserve')),
                dict(type='MtcTransfer',params=dict(arm='left',source='table',destination='utm_platen',operation='plan'))],2):
            self.store.save('demo',task(dict(node,id='step',label='step',children=[])),revision-1)
            run=self.c.start('demo',revision,'planning')
            self.assertFalse(self.store.list()[0].get('resets_specimen'))
            self.assertEqual(run['events'],[])
            self.rt.done('SUCCEEDED','')
    def test_recording_blocks_execution_even_if_status_becomes_stale(self):
        self.rt.teaching_status=lambda:{'available':False,'recording':True}
        with self.assertRaises(Conflict):self.c.start('demo',1,'simulation')
        self.assertFalse(hasattr(self.rt,'args'))
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.store=TaskStore(Path(self.tmp.name));self.store.save('demo',task(),None);self.rt=Runtime();self.c=RunController(self.store,self.rt)
    def tearDown(self):self.tmp.cleanup()
    def test_start_single_run_and_immutable_snapshot(self):
        run=self.c.start('demo',1,'simulation');self.assertEqual(run['status'],'STARTING')
        with self.assertRaises(Conflict):self.c.start('demo',1,'simulation')
        self.rt.accepted(True,'');self.assertEqual(self.c.get(run['id'])['status'],'RUNNING')
        self.rt.event({'node_id':'w1','status':'SUCCESS'});self.rt.done('SUCCEEDED','')
        self.assertEqual(self.c.get(run['id'])['node_states']['w1'],'SUCCESS')
        self.assertEqual(self.c.get(run['id'])['status'],'SUCCEEDED')
    def test_start_adds_saved_task_revision_to_transfer_xml(self):
        doc=task({'id':'transfer','type':'MtcTransfer','label':'Transfer','children':[],
                  'params':{'arm':'auto','source':'table','destination':'scale_pan','operation':'plan'}})
        self.store.save('demo',doc,1)
        with self.assertRaises(Conflict):self.c.start('demo',1,'simulation')
        self.assertFalse(hasattr(self.rt,'args'))
        run=self.c.start('demo',2,'simulation')
        node=ET.fromstring(self.rt.args[1]).find('.//MtcTransfer')
        self.assertEqual(node.attrib,{'name':'transfer',**doc['root']['params'],'task_id':'demo','revision':'2'})
        self.assertEqual(run['revision'],2)
        self.assertEqual(self.store.get('demo')['task'],doc)
    def test_saved_mtc_plan_uses_read_only_readiness_for_the_entire_tree(self):
        transfer = {'id': 'transfer', 'type': 'MtcTransfer', 'label': 'Transfer', 'children': [],
                    'params': {'arm': 'auto', 'source': 'table', 'destination': 'scale_pan', 'operation': 'plan'}}
        doc = task()
        doc['root']['children'].append(transfer)
        self.store.save('demo', doc, 1)
        self.rt.health = lambda: {'connected': True, 'ready': False, 'plan_ready': True, 'mode': 'planning'}
        run = self.c.start('demo', 2, 'planning')
        self.assertTrue(run['plan_only'])
        self.rt.done('SUCCEEDED', '')
        transfer['params']['operation'] = 'run'
        self.store.save('demo', doc, 2)
        with self.assertRaisesRegex(Conflict, 'not ready'):
            self.c.start('demo', 3, 'planning')
        transfer['params']['operation'] = 'plan'
        doc['root']['children'].append({'id': 'grip', 'type': 'Gripper', 'label': 'Open', 'children': [],
                                        'params': {'arm': 'left', 'command': 'open'}})
        self.store.save('demo', doc, 3)
        with self.assertRaisesRegex(Conflict, 'not ready'):
            self.c.start('demo', 4, 'planning')

    def test_printer_pick_plan_uses_preview_readiness(self):
        doc = task({'id': 'pick', 'type': 'MtcPrinterPick', 'label': 'Printer pick', 'children': [],
                    'params': {'arm': 'right', 'printer': 'printer_right', 'operation': 'plan'}})
        self.store.save('demo', doc, 1)
        self.rt.health = lambda: {'connected': True, 'ready': True, 'plan_ready': False, 'mode': 'planning',
                                  'plan_message': 'Planner unavailable'}
        with self.assertRaisesRegex(Conflict, 'Planner unavailable'):
            self.c.start('demo', 2, 'planning')
        self.rt.health = lambda: {'connected': True, 'ready': False, 'plan_ready': True, 'mode': 'planning'}
        self.assertTrue(self.c.start('demo', 2, 'planning')['plan_only'])

    def test_pause_status_is_ordered_and_cancel_remains_available(self):
        run = self.c.start('demo', 1, 'simulation')
        ident = run['id']
        with self.assertRaises(Conflict):
            self.c.set_paused(ident, True)
        self.rt.accepted(True, '')
        def pause(_, paused):
            if paused:
                self.rt.event({'event': 'pause', 'status': 'PAUSED', 'pause_revision': 2})
                return {'pause_state': 'PAUSING', 'pause_revision': 1}
            return {'pause_state': 'RUNNING', 'pause_revision': 3}
        self.rt.set_paused = pause
        self.assertEqual(self.c.set_paused(ident, True)['pause_state'], 'PAUSED')
        self.assertEqual(self.c.set_paused(ident, False)['pause_state'], 'RUNNING')
        self.rt.event({'event': 'pause', 'status': 'PAUSED', 'pause_revision': 2})
        self.assertEqual(self.c.get(ident)['pause_state'], 'RUNNING')
        self.rt.event({'event': 'pause', 'status': 'PAUSED', 'pause_revision': 4})
        self.assertEqual(self.c.cancel(ident)['status'], 'CANCELING')
        self.assertEqual(self.rt.canceled, ident)
        self.rt.done('CANCELED', '')
        with self.assertRaises(Conflict):
            self.c.set_paused(ident, False)
    def test_cancel_is_not_terminal_until_backend_confirms(self):
        run=self.c.start('demo',1,'simulation');self.c.cancel(run['id'])
        self.assertEqual(self.c.get(run['id'])['status'],'CANCELING')
        self.rt.accepted(True,'');self.assertEqual(self.rt.canceled,run['id'])
        self.assertEqual(self.c.get(run['id'])['status'],'CANCELING')
        self.rt.done('CANCELED','');self.assertEqual(self.c.get(run['id'])['status'],'CANCELED')
    def test_disconnected_or_mode_mismatch_never_dispatch(self):
        with self.assertRaises(Conflict):self.c.start('demo',1,'planning')
        self.rt.health=lambda:{'connected':False,'ready':False,'mode':'simulation'}
        with self.assertRaises(Conflict):self.c.start('demo',1,'simulation')
        self.assertFalse(hasattr(self.rt,'args'))
    def test_rejection_is_failure_not_running(self):
        run=self.c.start('demo',1,'simulation');self.rt.accepted(False,'busy');self.assertEqual(self.c.get(run['id'])['status'],'FAILED')
    def test_restart_does_not_retry_unresolved_action(self):
        run=self.c.start('demo',1,'simulation');rt=Runtime();new=RunController(self.store,rt)
        self.assertEqual(new.get(run['id'])['status'],'UNKNOWN')
        with self.assertRaises(Conflict):new.start('demo',1,'simulation')
        self.assertFalse(hasattr(rt,'args'))
    def test_unknown_cannot_resolve_when_client_goal_still_pending(self):
        run=self.c.start('demo',1,'simulation');self.c._done(run['id'],'UNKNOWN','timeout')
        self.rt.health=lambda:{'connected':True,'ready':True,'busy':False,'mode':'simulation'}
        self.rt.can_reconcile=lambda ident:False
        with self.assertRaises(Conflict):self.c.resolve(run['id'])
        self.rt.can_reconcile=lambda ident:True
        self.assertEqual(self.c.resolve(run['id'])['status'],'FAILED')
    def test_success_message_is_not_reported_as_error(self):
        run=self.c.start('demo',1,'simulation');self.rt.accepted(True,'')
        self.rt.event({'node_id':'w1','status':'SUCCESS'});self.rt.event({'node_id':'w1','status':'IDLE'})
        self.rt.done('SUCCEEDED','Workflow completed')
        result=self.c.get(run['id']);self.assertEqual(result['error'],'');self.assertEqual(result['node_states']['w1'],'SUCCESS')
    def test_unknown_goal_with_retained_handle_can_still_request_cancel(self):
        run=self.c.start('demo',1,'simulation');self.rt.accepted(True,'');self.c._done(run['id'],'UNKNOWN','link lost')
        self.rt.can_cancel=lambda ident:True
        self.c.cancel(run['id']);self.assertEqual(self.rt.canceled,run['id']);self.assertEqual(self.c.get(run['id'])['status'],'UNKNOWN')
        self.rt.done('CANCELED','');self.assertEqual(self.c.get(run['id'])['status'],'CANCELED')
    def test_final_node_event_can_arrive_after_action_result(self):
        run=self.c.start('demo',1,'simulation');self.rt.accepted(True,'')
        self.rt.event({'node_id':'root','status':'RUNNING'});self.rt.done('SUCCEEDED','done')
        self.rt.event({'node_id':'root','status':'SUCCESS'})
        self.assertEqual(self.c.get(run['id'])['node_states']['root'],'SUCCESS')
