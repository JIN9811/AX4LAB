"""Isolated HTTP and ROS-boundary state tests; never constructs a ROS node."""
import json
import threading
import time
import unittest
from concurrent.futures import Future
from types import SimpleNamespace
from rebot_tasks import connector
from rebot_tasks.client import ConnectorClient
from rebot_tasks.connector import ConnectorUnavailable
from rebot_tasks.store import Conflict
import test_server


class RecoveryAPITests(unittest.TestCase):
    req=test_server.ServerTests.req
    token=test_server.ServerTests.token
    tearDown=test_server.ServerTests.tearDown
    def setUp(self):
        test_server.ServerTests.setUp(self)
        self.calls=[]
        self.status={'enabled':False,'available':True,'busy':False,'phase':'idle','message':'Ready','incident_id':'fault-1','attempt_id':'','timestamp':time.time()}
        self.rt.recovery_status=lambda:dict(self.status)
        def configure(enabled):
            self.calls.append(('config',enabled));self.status['enabled']=enabled
            return {'success':True,**self.status}
        self.rt.configure_recovery=configure
        self.rt.start_recovery=lambda:self.calls.append(('start',)) or {'success':True,**self.status}
        self.rt.cancel_recovery=lambda:self.calls.append(('cancel',)) or {'success':True,**self.status}
    def test_patch_has_same_host_origin_and_token_boundary(self):
        h={'X-Rebot-Token':self.token()}
        self.assertEqual(self.req('PATCH','/api/recovery/config',{'enabled':True})[0],403)
        self.assertEqual(self.req('PATCH','/api/recovery/config',{'enabled':True},{**h,'Host':'evil.example'})[0],403)
        self.assertEqual(self.req('PATCH','/api/recovery/config',{'enabled':True},{**h,'Origin':'https://evil.example'})[0],403)
        self.assertEqual(self.calls,[])
        self.assertEqual(self.req('PATCH','/api/recovery/config',{'enabled':True},h)[0],200)
        self.assertEqual(self.calls,[('config',True)])
    def test_strict_boolean_and_empty_operation_bodies(self):
        h={'X-Rebot-Token':self.token()}
        for body in ({},{'enabled':1},{'enabled':'false'},{'enabled':None},{'enabled':True,'reset':True}):
            self.assertEqual(self.req('PATCH','/api/recovery/config',body,h)[0],400)
        for op in ('start','cancel'):
            self.assertEqual(self.req('POST','/api/recovery/'+op,{'enabled':True},h)[0],400)
            self.assertEqual(self.req('POST','/api/recovery/'+op,{})[0],403)
        self.assertEqual(self.calls,[])
    def test_client_status_toggle_and_explicit_start_remain_separate(self):
        client=ConnectorClient('http://127.0.0.1:'+str(self.port))
        self.assertTrue(hasattr(client,'recovery_status'),'Recovery client contract missing')
        self.assertFalse(client.recovery_status()['enabled'])
        self.assertTrue(client.configure_recovery(True)['enabled'])
        self.assertEqual(self.calls,[('config',True)])
        client.start_recovery();client.cancel_recovery()
        self.assertEqual(self.calls,[('config',True),('start',),('cancel',)])
    def test_unavailable_or_unknown_response_is_not_retried(self):
        def unavailable():
            self.calls.append(('start',));raise ConnectorUnavailable('Recovery acknowledgement unavailable; inspect status before retrying.')
        self.rt.start_recovery=unavailable
        h={'X-Rebot-Token':self.token()}
        self.assertEqual(self.req('POST','/api/recovery/start',{},h)[0],503)
        self.assertEqual(self.calls,[('start',)])
        self.rt.recovery_status=lambda:{**self.status,'available':False,'message':'Recovery coordinator not connected.'}
        self.assertFalse(self.req('GET','/api/recovery')[1]['available'])


class RecoveryStateTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(hasattr(connector,'RecoveryState'),'Recovery acknowledgement guard missing')
        self.now=1001.;self.state=connector.RecoveryState(wall_clock=lambda:self.now,monotonic=lambda:self.now)
        self.state.observe(self.status())
    def status(self,**updates):
        return {'enabled':False,'available':True,'busy':False,'phase':'idle','message':'Ready','incident_id':'fault-1','attempt_id':'','timestamp':1000.,**updates}
    def response(self,value):return SimpleNamespace(success=True,message=json.dumps(value))
    def test_stale_status_cannot_clear_busy_or_change_confirmed_config(self):
        self.state.observe(self.status(enabled=True,busy=True,phase='recovering',attempt_id='a',timestamp=1000.2))
        self.assertFalse(self.state.observe(self.status(timestamp=1000.1)))
        self.assertTrue(self.state.snapshot(True)['busy']);self.assertTrue(self.state.snapshot(True)['enabled'])
        self.now+=4
        self.assertFalse(self.state.snapshot(True)['available']);self.assertTrue(self.state.snapshot(True)['busy'])
    def test_pending_start_blocks_duplicate_and_late_ack_settles(self):
        command=self.state.begin('start');future=Future();self.state.bind(command,future)
        with self.assertRaises(Conflict):self.state.begin('start')
        self.state.observe(self.status(timestamp=1000.1))
        self.assertTrue(self.state.snapshot(True)['busy'])
        self.assertFalse(self.state.reconcile(self.status(timestamp=1000.2),self.state.epoch))
        future.set_result(self.response(self.status(busy=True,phase='recovering',attempt_id='a',timestamp=1000.3)))
        self.assertTrue(command['ready'].is_set());self.assertIsNone(command['error'])
        self.assertFalse(self.state.snapshot(True)['pending']);self.assertTrue(self.state.snapshot(True)['busy'])
    def test_failed_config_never_optimistically_changes_enabled(self):
        command=self.state.begin('config',True);future=Future();self.state.bind(command,future)
        self.assertFalse(self.state.snapshot(True)['enabled'])
        future.set_result(SimpleNamespace(success=False,message='Config write failed'))
        self.assertIsInstance(command['error'],ValueError)
        self.assertFalse(self.state.snapshot(True)['enabled'])
    def test_malformed_or_stale_ack_keeps_unknown_until_new_status_read(self):
        command=self.state.begin('start');future=Future();self.state.bind(command,future)
        future.set_result(self.response(self.status(timestamp=900.)))
        self.assertIsInstance(command['error'],ConnectorUnavailable)
        self.assertTrue(self.state.snapshot(True)['unknown'])
        self.state.observe(self.status(timestamp=1000.5))
        with self.assertRaises(Conflict):self.state.begin('start')
        self.assertTrue(self.state.reconcile(self.status(timestamp=1000.6),self.state.epoch))
        self.assertFalse(self.state.snapshot(True)['unknown'])
    def test_config_ack_must_confirm_requested_boolean(self):
        command=self.state.begin('config',True);future=Future();self.state.bind(command,future)
        future.set_result(self.response(self.status(enabled=False,timestamp=1000.2)))
        self.assertIsInstance(command['error'],ConnectorUnavailable)
        self.assertFalse(self.state.snapshot(True)['enabled'])
    def test_future_exception_is_consumed_and_cancel_can_follow_pending_start(self):
        command=self.state.begin('start');future=Future();self.state.bind(command,future)
        self.state.begin('cancel')
        future.set_exception(RuntimeError('transport failed'))
        self.assertIsInstance(command['error'],ConnectorUnavailable)
        self.assertTrue(self.state.snapshot(True)['unknown'])
    def test_read_started_before_new_command_cannot_clear_uncertain_outcome(self):
        old_epoch=self.state.epoch
        command=self.state.begin('config',True);future=Future();self.state.bind(command,future)
        future.set_result(SimpleNamespace(success=True,message='invalid JSON'))
        self.assertFalse(self.state.reconcile(self.status(timestamp=1000.4),old_epoch))
        self.assertTrue(self.state.snapshot(True)['unknown'])
        self.assertFalse(self.state.snapshot(True)['enabled'])
