"""Isolated ROS transport test: all hardware and Home services are fakes."""
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
import uuid
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import rclpy
from rclpy.node import Node
from rclpy.executors import MultiThreadedExecutor
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.qos import QoSProfile,DurabilityPolicy
from std_msgs.msg import String
from std_srvs.srv import Trigger,SetBool
from rcl_interfaces.srv import SetParameters
from rcl_interfaces.msg import SetParametersResult
from error_recovery import RecoveryCoordinator
from error_recovery_policy import RecoveryGate


class FakePlant(Node):
    def __init__(self):
        super().__init__('fake_recovery_plant')
        self.group=ReentrantCallbackGroup();self.gate=RecoveryGate();self.calls=[]
        self.incident_id='existing';self.fault=True;self.recovery={};self.fail_home=False;self.stall=False
        self.last_incident='existing';self.incident_time=time.time()
        self.delay_reports=False;self.delay_until=0.
        self.home_status={'phase':'IDLE','busy':False};self.lock=threading.RLock()
        qos=QoSProfile(depth=1,durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.output=self.create_publisher(String,'/hardware/output_status',10)
        self.search=self.create_publisher(String,'/grasp_search/status',qos)
        self.create_subscription(String,'/planning/recovery/status',self.status,10)
        self.coordinator_status={}
        for op in ('start','cancel','finish'):
            self.create_service(Trigger,'/hardware/recovery/'+op,lambda q,r,op=op:self.owner(op,r),callback_group=self.group)
        self.create_service(SetBool,'/hardware/recovery/home_mode',self.mode,callback_group=self.group)
        self.create_service(SetParameters,'/planning/recovery/gate',self.gate_request,callback_group=self.group)
        self.create_service(Trigger,'/grasp_search/stop',self.stop,callback_group=self.group)
        self.create_service(Trigger,'/grasp_search/recovery_home',self.home,callback_group=self.group)
        self.create_timer(.05,self.publish)
    def status(self,msg):self.coordinator_status=json.loads(msg.data)
    def publish(self):
        if self.incident_id!=self.last_incident:self.last_incident=self.incident_id;self.incident_time=time.time()
        self.output.publish(String(data=json.dumps({'timestamp':time.time(),'fault':'fault18' if self.fault else '',
            'motor_fault_incident':{'id':self.incident_id,'side':'right','motor_id':2,'flags':18,'timestamp':self.incident_time},
            'recovery':{} if time.monotonic()<self.delay_until else self.recovery,'tracking':{'left':False,'right':False}})))
        self.search.publish(String(data=json.dumps({**self.home_status,'timestamp':time.time()})))
    def owner(self,op,response):
        self.calls.append(op)
        if op=='start':
            attempt=uuid.uuid5(uuid.NAMESPACE_URL,'motor-recovery:'+self.incident_id).hex
            if self.coordinator_status.get('phase')!='RECOVERING' or self.coordinator_status.get('attempt_id')!=attempt:
                response.success=False;response.message='Missing coordinator lease';return response
            self.recovery=dict(busy=True,phase='PREFLIGHT' if self.stall else 'READY',homing_allowed=not self.stall,attempt_id=attempt)
            if self.delay_reports:self.delay_until=time.monotonic()+.4
            if not self.stall:self.fault=False
        elif op=='cancel':self.recovery.update(phase='CANCELED',homing_allowed=False)
        elif op=='finish':self.recovery['busy']=False
        self.publish();response.success=True;response.message='ok';return response
    def mode(self,request,response):
        self.calls.append(('mode',request.data));response.success=True;response.message='ok';return response
    def gate_request(self,request,response):
        body=json.loads(request.parameters[0].value.string_value)
        if body['op']=='claim':self.gate.claim(body['attempt_id'])
        elif body['op']=='release':self.gate.release(body['attempt_id'],False)
        response.results=[SetParametersResult(successful=True,reason=json.dumps({'idle':True,'scan_reserved':False}))];return response
    def stop(self,request,response):
        self.calls.append('stop');self.home_status['busy']=False
        response.success=True;response.message='stopped';return response
    def home(self,request,response):
        self.calls.append('home')
        self.home_status={'phase':'FAILED' if self.fail_home else 'HOME_DONE','busy':False,'detail':'injected home failure',
            'home_completion':{'recovery_attempt_id':self.recovery['attempt_id'],'sides':['left','right']}}
        self.publish();response.success=True;response.message='accepted';return response


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        rclpy.init();self.plant=FakePlant();self.node=RecoveryCoordinator(self.root/'config.json',self.root/'ledger.json')
        self.executor=MultiThreadedExecutor(num_threads=6)
        self.executor.add_node(self.node);self.executor.add_node(self.plant)
        self.thread=threading.Thread(target=self.executor.spin,daemon=True);self.thread.start()
        self.wait(lambda:self.node.status()['available'])
    def tearDown(self):
        self.node.cancel_event.set()
        if self.node.worker:self.node.worker.join(8)
        self.executor.shutdown(timeout_sec=2);self.thread.join(2)
        self.node.destroy_node();self.plant.destroy_node();rclpy.shutdown();self.temp.cleanup()
    def wait(self,predicate,timeout=10):
        end=time.monotonic()+timeout
        while time.monotonic()<end:
            if predicate():return
            time.sleep(.05)
        self.fail('timeout: '+str(self.node.status())+' calls='+str(self.plant.calls))
    def test_existing_fault_does_not_start_on_enable_and_new_fault_returns_home_once(self):
        result=self.node.configure(SetBool.Request(data=True),SetBool.Response())
        self.assertTrue(result.success);time.sleep(.7)
        self.assertNotIn('start',self.plant.calls)
        self.plant.incident_id='new';self.wait(lambda:self.node.current_phase=='DONE')
        self.assertEqual(self.plant.calls.count('start'),1);self.assertEqual(self.plant.calls.count('home'),1)
        self.assertIsNone(self.plant.gate.token)
        self.plant.fault=True;time.sleep(.5)
        self.assertFalse(self.node.start_service(Trigger.Request(),Trigger.Response()).success)
    def test_manual_recovery_home_failure_never_retries(self):
        self.plant.fail_home=True
        self.assertTrue(self.node.start_service(Trigger.Request(),Trigger.Response()).success)
        self.wait(lambda:not self.node.busy)
        self.assertEqual(self.node.current_phase,'FAILED')
        self.assertEqual(self.plant.calls.count('home'),1)
        self.assertIn('cancel',self.plant.calls)
    def test_owner_service_ack_can_precede_periodic_status(self):
        self.plant.delay_reports=True
        self.assertTrue(self.node.start_service(Trigger.Request(),Trigger.Response()).success)
        self.wait(lambda:not self.node.busy)
        self.assertEqual(self.node.current_phase,'DONE')
    def test_late_active_task_prevents_idle_confirmation(self):
        self.node.gate('claim','test')
        self.node.action_states['/bt_console/execute_tree']={'late':2}
        self.assertFalse(self.node.idle('test'))
        self.node.action_states['/bt_console/execute_tree']['late']=5
        self.assertTrue(self.node.idle('test'))
    def test_enable_without_fresh_output_does_not_recover_existing_fault(self):
        with self.node.lock:
            self.node.output={};self.node.output_at=float('-inf')
            self.node.configure(SetBool.Request(data=True),SetBool.Response())
            self.assertFalse(self.node.ledger.initialized)
        time.sleep(.8)
        self.assertNotIn('start',self.plant.calls)
    def test_fault_predating_enable_but_delivered_later_is_not_automatic(self):
        self.node.configure(SetBool.Request(data=True),SetBool.Response())
        self.plant.incident_id=self.plant.last_incident='late-old-fault'
        self.plant.incident_time=self.node.automatic_since-1
        time.sleep(.8)
        self.assertNotIn('start',self.plant.calls)
    def test_cancel_before_ready_never_goes_home(self):
        self.plant.stall=True
        self.assertTrue(self.node.start_service(Trigger.Request(),Trigger.Response()).success)
        self.wait(lambda:'start' in self.plant.calls)
        self.node.cancel_service(Trigger.Request(),Trigger.Response())
        self.wait(lambda:not self.node.busy)
        self.assertNotIn('home',self.plant.calls)
        self.assertEqual(self.node.current_phase,'CANCELED')

if __name__=='__main__':unittest.main()
