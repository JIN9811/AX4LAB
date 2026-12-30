"""Run the real adapter methods with only ROS imports and transports replaced."""
import importlib.util
import json
from pathlib import Path
import sys
import threading
import time
import unittest
from concurrent.futures import Future
from types import SimpleNamespace
from unittest.mock import patch
from rebot_tasks.connector import ConnectorUnavailable,RecoveryState
from rebot_tasks.store import Conflict

class Service:
    Request=SimpleNamespace

class Transport:
    def __init__(self,future=None,ready=True):self.future=future or Future();self.ready=ready;self.requests=[];self.removed=[]
    def service_is_ready(self):return self.ready
    def call_async(self,request):self.requests.append(request);return self.future
    def remove_pending_request(self,future):self.removed.append(future)


def load_adapter():
    modules={
        'rclpy':SimpleNamespace(), 'rclpy.action':SimpleNamespace(ActionClient=object),
        'rclpy.executors':SimpleNamespace(MultiThreadedExecutor=object),'rclpy.node':SimpleNamespace(Node=object),
        'rclpy.parameter':SimpleNamespace(Parameter=object),
        'rclpy.qos':SimpleNamespace(QoSProfile=SimpleNamespace,DurabilityPolicy=SimpleNamespace(TRANSIENT_LOCAL=1),ReliabilityPolicy=SimpleNamespace(RELIABLE=1)),
        'action_msgs.msg':SimpleNamespace(GoalStatus=object),'std_msgs.msg':SimpleNamespace(String=SimpleNamespace),
        'std_srvs.srv':SimpleNamespace(Trigger=Service,SetBool=Service),
        'btcpp_ros2_interfaces.action':SimpleNamespace(ExecuteTree=object),'rcl_interfaces.srv':SimpleNamespace(SetParameters=Service)}
    spec=importlib.util.spec_from_file_location('rebot_tasks._recovery_test_adapter',Path(__file__).parents[1]/'rebot_tasks/ros_runtime.py')
    module=importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules,modules):spec.loader.exec_module(module)
    return module


class RecoveryROSTests(unittest.TestCase):
    def test_live_cleanup_preserves_terminal_action_result(self):
        rt = self.health_runtime()
        rt.info_time = 100.
        req = dict(started=20., last_event=101., handle=object(), result_future=Future())
        self.assertFalse(rt._result_lost(req, 104.4))
        self.assertFalse(rt._result_lost(req, 113.))
        self.assertTrue(rt._result_lost(req, 117.))
        rt.action = SimpleNamespace(server_is_ready=lambda: False)
        self.assertTrue(rt._result_lost(req, 104.4))
        req['result_future'].set_result(object())
        self.assertFalse(rt._result_lost(req, 104.4))

    def health_runtime(self, **owner):
        rt=self.rt;rt.requests={};rt.info_time=time.monotonic()
        rt.info={'mode':'planning','busy':False,'ready':False,'plan_ready':True,
                 'native_plan_ready':True,'recovery_required':False,'unresolved':False,
                 'message':'Planning owner unavailable'}
        rt.action=SimpleNamespace(server_is_ready=lambda:True)
        rt.mtc_client=Transport()
        rt.mtc_recovery_clients={k:Transport() for k in ('check','rearm','search','native')}
        rt._mtc_heartbeat={'job':{'busy':False},'worker_busy':False,'timestamp':time.time(),
                           'received':time.monotonic(),'recovery_required':False}
        rt._owner_received=time.monotonic()
        rt._owner_status={'timestamp':time.time(),'enabled':True,'hold_requested':True,
                          'released_sides':[],'fault':'','feedback_errors':{},
                          'tracking':{'left':False,'right':False},'recovery':{'busy':False},
                          'teaching':{'left':{'phase':'HOLD'},'right':{'phase':'HOLD'}},
                          'teaching_rearm':False,'gravity_compensation':True,'gravity_ready':True,
                          **owner}
        return rt

    def test_health_exposes_hold_recovery_without_disabling_plan_or_claiming_incident(self):
        rt=self.health_runtime();health=rt.health()
        self.assertIn('execution_recovery',health)
        recovery=health['execution_recovery']
        self.assertEqual(recovery['state'],'hold');self.assertTrue(recovery['recoverable'])
        self.assertIn('HOLD',recovery['message'])
        self.assertTrue(health['plan_ready']);self.assertFalse(health['ready'])
        self.assertFalse(health['recovery_required'])
        self.assertTrue(all(not c.requests for c in rt.mtc_recovery_clients.values()))

    def test_off_without_reply_is_not_software_recoverable(self):
        rt=self.health_runtime(enabled=False,released_sides=['right'],off_unconfirmed=['left'])
        state=rt.health()['execution_recovery']
        self.assertEqual(state['state'],'fault')
        self.assertIn('unconfirmed on left',state['message'])
        self.assertFalse(state['recoverable'])

    def test_execution_recovery_distinguishes_fault_off_stale_and_busy(self):
        cases=[({'enabled':False,'released_sides':['left','right']},'torque_off'),
               ({'released_sides':['left']},'torque_off'),
               ({'fault':'left J2 fault'},'fault'),
               ({'feedback_errors':{'left':'encoder missing'}},'fault'),
               ({'gravity_ready':False},'fault'),
               ({'tracking':{'left':True,'right':False}},'busy'),
               ({'recovery':{'busy':True}},'busy'),
               ({'teaching':{'left':{'phase':'ACTIVE'}}},'busy'),
               ({'teaching_rearm':True},'busy'),
               ({'timestamp':time.time()-5},'stale')]
        for owner,state in cases:
            with self.subTest(owner=owner):
                rt=self.health_runtime(**owner);value=rt.health().get('execution_recovery',{})
                self.assertEqual(value.get('state'),state);self.assertFalse(value['recoverable'])
        rt=self.health_runtime();rt._owner_received-=5
        self.assertEqual(rt.health()['execution_recovery']['state'],'stale')

    def test_existing_interruption_and_recovery_transitions_stay_visible(self):
        rt=self.health_runtime(hold_requested=False);rt.info['recovery_required']=True
        value=rt.health().get('execution_recovery',{})
        self.assertTrue(value.get('recoverable'))
        rt.info.update(recovery_required=False,ready=True,message='')
        self.assertEqual(rt.health()['execution_recovery']['state'],'ready')
        rt.info['unresolved']=True
        self.assertFalse(rt.health()['execution_recovery']['recoverable'])
        rt.info['unresolved']=False;rt.info['busy']=True
        self.assertEqual(rt.health()['execution_recovery']['state'],'busy')

    def test_ready_recovery_is_idempotent_without_service_calls(self):
        rt=self.health_runtime(hold_requested=False);rt.info.update(ready=True,message='')
        for client in rt.mtc_recovery_clients.values():client.ready=False
        result=rt.recover_mtc()
        self.assertFalse(result['motion_executed'])
        self.assertTrue(all(not c.requests for c in rt.mtc_recovery_clients.values()))

    def test_owner_cache_uses_sensor_timestamp_and_drops_raw_motor_arrays(self):
        rt=self.health_runtime();owner={**rt._owner_status,'raw':{'left':[999]*100}}
        rt._owner_status_message(SimpleNamespace(data=json.dumps(owner)))
        self.assertNotIn('raw',rt._owner_status)
        self.assertEqual(rt.health()['execution_recovery']['state'],'hold')
        rt._owner_status_message(SimpleNamespace(data=json.dumps({**owner,'timestamp':time.time()-5})))
        self.assertEqual(rt.health()['execution_recovery']['state'],'stale')

    def test_simulation_does_not_require_hardware_recovery(self):
        rt=self.health_runtime();rt.mode='simulation';rt.info.update(mode='simulation',ready=True)
        rt._owner_status={};rt._owner_received=0
        state=rt.health()['execution_recovery']
        self.assertEqual(state['state'],'ready');self.assertFalse(state['recoverable'])

    def test_specimen_reset_waits_for_confirmed_cleanup_not_just_command_acceptance(self):
        rt=self.rt;rt.info={'busy':False};rt.requests={}
        rt.specimen_reset_client=Transport()
        rt.specimen_reset_client.future.set_result(SimpleNamespace(success=True,message='Specimen removed; no motor commands'))
        result=rt.reset_specimen()
        self.assertTrue(result['cleared']);self.assertFalse(result['motion_executed'])
        self.assertEqual(len(rt.specimen_reset_client.requests),1)
        self.assertTrue(all(not c.requests for c in rt.recovery_clients.values()))

    def test_specimen_reset_reports_rejection_and_does_not_arm_robot(self):
        rt=self.rt;rt.info={'busy':False};rt.requests={};rt.specimen_reset_client=Transport()
        rt.specimen_reset_client.future.set_result(SimpleNamespace(success=False,message='Stop active motion'))
        with self.assertRaisesRegex(ConnectorUnavailable,'Stop active motion'):rt.reset_specimen()
        self.assertTrue(all(not c.requests for c in rt.recovery_clients.values()))

    def test_idle_feedback_recovery_reconciles_only_the_interrupted_read(self):
        rt=self.health_runtime(fault='CAN gap', feedback_reset_available=True)
        rt.mtc_recovery_clients['communication']=Transport()
        rt._owner_status_message(SimpleNamespace(data=json.dumps(rt._owner_status)))
        self.assertFalse(rt.idle_feedback_due())
        rt._gap_retry_at=0.
        with patch.object(rt,'recover_mtc',side_effect=ConnectorUnavailable('Not ready yet')):
            with self.assertRaises(ConnectorUnavailable):
                rt.recover_idle_feedback()
        self.assertFalse(rt.idle_feedback_due())
        restored=dict(rt._owner_status, fault='',feedback_reset_available=False,
                      link_recovery=dict(phase='hold_restored',restored=True,recovered_at=time.time()))
        rt._owner_status_message(SimpleNamespace(data=json.dumps(restored)))
        rt._gap_retry_at=0.
        with patch.object(rt,'recover_mtc') as recover:
            self.assertTrue(rt.recover_idle_feedback())
            self.assertFalse(rt.recover_idle_feedback())
            recover.assert_called_once()
        rt._owner_status_message(SimpleNamespace(data=json.dumps(dict(restored, fault='motor 2 fault 16'))))
        self.assertFalse(rt.idle_feedback_due())

    def test_idle_link_does_not_clear_user_hold_or_interrupt_action(self):
        for updates in ({'tracking':{'right':True}}, {'feedback_errors':{'right':'timeout'}},
                        {'enabled':False}, {'released_sides':['left']}, {'teaching_rearm':True},
                        {'feedback_reset_available':False, 'fault':''}):
            rt=self.health_runtime(**dict({'fault':'gap','feedback_reset_available':True}, **updates))
            rt.mtc_recovery_clients['communication']=Transport()
            rt._owner_status_message(SimpleNamespace(data=json.dumps(rt._owner_status)))
            rt._gap_retry_at=0.
            with patch.object(rt,'recover_mtc') as recover:
                self.assertFalse(rt.recover_idle_feedback())
                recover.assert_not_called()

    def test_feedback_retry_waits_for_owner_before_rearming_without_torque_change(self):
        rt=self.health_runtime(fault='CAN gap',feedback_reset_available=True)
        rt.pending_info=None
        self.assertFalse(rt.health()['execution_recovery']['recoverable'])
        rt.mtc_recovery_clients['communication']=Transport()
        self.assertTrue(rt.health()['execution_recovery']['recoverable'])
        order=[]
        for key,client in rt.mtc_recovery_clients.items():
            client.future.set_result(SimpleNamespace(success=True,message='ok'))
            def fire(req,key=key,client=client):
                order.append(key)
                if key=='communication':
                    status=dict(rt._owner_status, timestamp=time.time()+.001, fault='')
                    status.pop('feedback_reset_available')
                    rt._owner_status_message(SimpleNamespace(data=json.dumps(status)))
                return client.future
            client.call_async=fire
        rt.info_client=Transport()
        rt.info_client.future.set_result(SimpleNamespace(success=True,message='{"ready":true}'))
        self.assertFalse(rt.recover_mtc()['motion_executed'])
        self.assertEqual(order,['communication','check','rearm','search','native'])
        self.assertTrue(rt._owner_status['enabled'])

    def test_mtc_recovery_orders_rearm_and_both_reconciliations_without_execution(self):
        rt=self.rt
        rt.info={'busy':False};rt.requests={};rt.pending_info=None
        rt.mtc_recovery_clients={k:Transport() for k in ('check','rearm','search','native')}
        order=[]
        for name,client in rt.mtc_recovery_clients.items():
            client.future.set_result(SimpleNamespace(success=True,message='ok'))
            original=client.call_async
            client.call_async=lambda req,name=name,original=original:(order.append(name),original(req))[1]
        rt.info_client=Transport();rt.info_client.future.set_result(SimpleNamespace(success=True,message=json.dumps({'ready':True,'recovery_required':False})))
        result=rt.recover_mtc()
        self.assertEqual(order,['check','rearm','search','native'])
        self.assertIs(result['motion_executed'],False)
        self.assertIs(rt.info['ready'],True)

    def test_mtc_recovery_does_not_rearm_when_worker_rejects_or_native_unresolved(self):
        rt=self.rt;rt.info={'busy':False,'unresolved':False};rt.requests={}
        rt.mtc_recovery_clients={k:Transport() for k in ('check','rearm','search','native')}
        rt.mtc_recovery_clients['check'].future.set_result(SimpleNamespace(success=False,message='active motion'))
        with self.assertRaisesRegex(ConnectorUnavailable,'active motion'):rt.recover_mtc()
        self.assertEqual(rt.mtc_recovery_clients['rearm'].requests,[])
        rt.info['unresolved']=True
        with self.assertRaises(Conflict):rt.recover_mtc()

    def test_software_recovery_skips_rearm_for_torque_off_or_already_ready_owner(self):
        rt=self.rt;rt.info={'busy':False};rt.requests={};rt.pending_info=None
        for enabled in (False,True):
            rt.mtc_recovery_clients={k:Transport() for k in ('check','rearm','search','native')}
            for client in rt.mtc_recovery_clients.values():client.future.set_result(SimpleNamespace(success=True,message='ok'))
            check=rt.mtc_recovery_clients['check'];check.future=Future()
            check.future.set_result(SimpleNamespace(success=True,message=json.dumps({'requires_rearm':False,'torque_enabled':enabled})))
            rt.info_client=Transport();rt.info_client.future.set_result(SimpleNamespace(success=True,message=json.dumps({'ready':enabled,'recovery_required':False})))
            result=rt.recover_mtc()
            self.assertEqual(rt.mtc_recovery_clients['rearm'].requests,[])
            self.assertFalse(result['motion_executed'])
            self.assertEqual(rt.info['ready'],enabled)

    def test_lost_mtc_recovery_reply_allows_retry_without_claiming_ready(self):
        rt=self.health_runtime(hold_requested=False)
        rt.info.update(ready=True,message='');rt.pending_info=None
        lost=rt.mtc_recovery_clients['check'];pending=lost.future
        with patch.object(self.module,'RECOVERY_ACK_TIMEOUT',.001):
            with self.assertRaises(ConnectorUnavailable):rt._recovery_trigger(lost,'check')
        state=rt.health()
        self.assertFalse(state['busy'])
        self.assertFalse(state['ready'])
        self.assertTrue(state['recovery_required'])
        self.assertTrue(state['execution_recovery']['recoverable'])
        self.assertIn('check',state['message'])
        self.assertTrue(pending.cancelled());self.assertEqual(lost.removed,[pending])
        self.assertFalse(rt._mtc_recovery_waiting())
        # The next attempt must check current hardware again, not reuse the
        # lost response or declare success from the old healthy status.
        for client in rt.mtc_recovery_clients.values():
            client.future=Future()
            client.future.set_result(SimpleNamespace(success=True,message='ok'))
        lost.future=Future();lost.future.set_result(SimpleNamespace(success=True,message=json.dumps(
            {'requires_rearm':False,'torque_enabled':True})))
        rt.info_client=Transport();rt.info_client.future.set_result(SimpleNamespace(success=True,
            message=json.dumps(rt.info)))
        result=rt.recover_mtc()
        self.assertFalse(result['motion_executed'])
        self.assertEqual(len(lost.requests),2)
        self.assertEqual(rt.mtc_recovery_clients['rearm'].requests,[])
        self.assertFalse(rt.health()['recovery_required'])

    def test_confirmed_both_off_can_clear_interrupted_job_without_rearm_service(self):
        rt=self.health_runtime(enabled=False,released_sides=['left','right'])
        rt.info['recovery_required']=True
        rt.pending_info=None
        rt.mtc_recovery_clients['rearm'].ready=False
        status=rt.health()['execution_recovery']
        self.assertEqual(status['state'],'torque_off')
        self.assertTrue(status['recoverable'])
        for name,client in rt.mtc_recovery_clients.items():
            body={'requires_rearm':False,'torque_enabled':False} if name=='check' else {}
            client.future.set_result(SimpleNamespace(success=True,message=json.dumps(body)))
        rt.info_client=Transport()
        rt.info_client.future.set_result(SimpleNamespace(success=True,message=json.dumps(dict(rt.info,recovery_required=False))))
        self.assertFalse(rt.recover_mtc()['motion_executed'])
        self.assertEqual(rt.mtc_recovery_clients['rearm'].requests,[])
        self.assertFalse(rt.health()['ready'])
        self.assertFalse(rt.health()['execution_recovery']['recoverable'])

    def test_live_gap_has_progress_and_no_false_ready_while_owner_recovers(self):
        rt=self.health_runtime(fault='left: Motor 3 on can1: no fresh mode 2 status')
        rt.info['ready']=True
        rt._owner_status_message(SimpleNamespace(data=json.dumps(dict(rt._owner_status,
            link_recovery=dict(phase='confirming_hold',restored=False,samples=2)))))
        health=rt.health()
        self.assertFalse(health['ready'])
        self.assertEqual(health['execution_recovery']['link_phase'],'confirming_hold')
        self.assertEqual(health['execution_recovery']['samples'],2)
        self.assertFalse(health['execution_recovery']['recoverable'])
        rt._owner_status.update(fault='',link_recovery=dict(phase='hold_restored',restored=True))
        self.assertTrue(rt.health()['execution_recovery']['recoverable'])

    def test_failed_second_reconciliation_keeps_retry_available(self):
        rt=self.health_runtime(hold_requested=False)
        rt.info.update(ready=True,message='')
        native=rt.mtc_recovery_clients['native']
        native.future.set_result(SimpleNamespace(success=False,message='not ready'))
        with self.assertRaises(ConnectorUnavailable):
            rt._recovery_trigger(native,'native')
        self.assertFalse(rt.health()['ready'])
        self.assertTrue(rt.health()['execution_recovery']['recoverable'])

    def test_native_interruption_after_reply_cannot_be_reported_as_recovered(self):
        rt=self.health_runtime(hold_requested=False)
        rt.pending_info=None
        rt.info.update(recovery_required=True,message='Native reconciliation pending')
        for client in rt.mtc_recovery_clients.values():
            client.future.set_result(SimpleNamespace(success=True,message='{"requires_rearm":false}'))
        rt.info_client=Transport()
        rt.info_client.future.set_result(SimpleNamespace(success=True,message=json.dumps(rt.info)))
        with self.assertRaisesRegex(ConnectorUnavailable,'Native reconciliation pending'):
            rt.recover_mtc()
        self.assertTrue(rt.health()['recovery_required'])
        self.assertFalse(rt.health()['ready'])

    def setUp(self):
        self.module=load_adapter();self.rt=self.module.RosRuntime.__new__(self.module.RosRuntime)
        self.assertTrue(hasattr(self.rt,'start_recovery'),'ROS recovery methods missing')
        self.rt.mode='planning';self.rt.lock=threading.RLock();self.rt.recovery=RecoveryState()
        self.rt.recovery_clients={name:Transport() for name in ('status','config','start','cancel')}
        self.rt.recovery.observe(self.status())
    def status(self,**values):return {'enabled':False,'available':True,'busy':False,'phase':'idle','message':'Ready','incident_id':'incident','attempt_id':'','timestamp':time.time(),**values}
    def test_config_only_dispatches_confirmed_setbool(self):
        client=self.rt.recovery_clients['config'];client.future.set_result(SimpleNamespace(success=True,message=json.dumps(self.status(enabled=True))))
        result=self.rt.configure_recovery(True)
        self.assertTrue(result['enabled']);self.assertIs(client.requests[0].data,True)
        self.assertEqual(self.rt.recovery_clients['start'].requests,[])
        with self.assertRaises(ValueError):self.rt.configure_recovery(1)
        self.assertEqual(len(client.requests),1)
    def test_timeout_retains_pending_request_until_late_response_without_duplicate(self):
        with patch.object(self.module,'RECOVERY_ACK_TIMEOUT',.01):
            with self.assertRaises(ConnectorUnavailable):self.rt.start_recovery()
        self.assertTrue(self.rt.recovery_status()['pending'])
        with self.assertRaises(Conflict):self.rt.start_recovery()
        client=self.rt.recovery_clients['start'];self.assertEqual(len(client.requests),1)
        client.future.set_result(SimpleNamespace(success=True,message=json.dumps(self.status(busy=True,phase='recovering',attempt_id='attempt'))))
        self.assertFalse(self.rt.recovery_status()['pending']);self.assertTrue(self.rt.recovery_status()['busy'])
    def test_unavailable_coordinator_preserves_confirmed_config_without_dispatch(self):
        self.rt.recovery.observe(self.status(enabled=True))
        for client in self.rt.recovery_clients.values():client.ready=False
        self.assertFalse(self.rt.recovery_status()['available']);self.assertTrue(self.rt.recovery_status()['enabled'])
        with self.assertRaises(ConnectorUnavailable):self.rt.start_recovery()
        self.assertEqual(self.rt.recovery_clients['start'].requests,[])
