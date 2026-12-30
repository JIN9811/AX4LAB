#!/usr/bin/env python3
"""Conditional fault recovery coordinator. Sole CAN owner performs motor writes."""
import argparse
import json
from pathlib import Path
import threading
import time

import rclpy
from rclpy.node import Node
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.qos import QoSProfile, DurabilityPolicy
from std_msgs.msg import String
from std_srvs.srv import Trigger, SetBool
from rcl_interfaces.srv import SetParameters
from rcl_interfaces.msg import Parameter, ParameterValue, ParameterType
from action_msgs.srv import CancelGoal
from action_msgs.msg import GoalStatusArray
from error_recovery_policy import RecoverySettings, IncidentLedger
from error_recovery_workflow import recover_and_home

ROOT=Path(__file__).resolve().parents[1]


class RecoveryCoordinator(Node):
    def __init__(self, config, ledger):
        super().__init__('planning_error_recovery')
        self.lock=threading.RLock();self.cancel_event=threading.Event()
        self.settings=RecoverySettings(config);self.ledger=IncidentLedger(ledger)
        self.automatic_since=time.time()
        self.output={};self.search={};self.output_at=self.search_at=float('-inf')
        self.busy=False;self.current_phase='IDLE';self.message='Automatic recovery is disabled' if not self.settings.enabled else 'Waiting for a new fault'
        self.incident_id='';self.attempt_id='';self.worker=None
        self.group=ReentrantCallbackGroup();self.rpc_clients={};self.action_states={};self.cancelled_goals={}
        qos=QoSProfile(depth=1,durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.publisher=self.create_publisher(String,'/planning/recovery/status',qos)
        self.create_subscription(String,'/hardware/output_status',self.on_output,10,callback_group=self.group)
        self.create_subscription(String,'/grasp_search/status',self.on_search,qos,callback_group=self.group)
        for name in ('start','cancel','finish'):
            self.rpc_clients['owner_'+name]=self.create_client(Trigger,'/hardware/recovery/'+name,callback_group=self.group)
        self.rpc_clients['mode']=self.create_client(SetBool,'/hardware/recovery/home_mode',callback_group=self.group)
        self.rpc_clients['gate']=self.create_client(SetParameters,'/planning/recovery/gate',callback_group=self.group)
        self.rpc_clients['stop']=self.create_client(Trigger,'/grasp_search/stop',callback_group=self.group)
        self.rpc_clients['home']=self.create_client(Trigger,'/grasp_search/recovery_home',callback_group=self.group)
        for action in ('/bt_console/execute_tree','/execute_task_solution','/mtc_native/execute_task_solution','/move_action','/execute_trajectory'):
            self.rpc_clients['cancel:'+action]=self.create_client(CancelGoal,action+'/_action/cancel_goal',callback_group=self.group)
            self.create_subscription(GoalStatusArray,action+'/_action/status',lambda msg,a=action:self.on_actions(a,msg),qos,callback_group=self.group)
        self.create_service(Trigger,'/planning/recovery/status',self.status_service,callback_group=self.group)
        self.create_service(SetBool,'/planning/recovery/config',self.configure,callback_group=self.group)
        self.create_service(Trigger,'/planning/recovery/start',self.start_service,callback_group=self.group)
        for side in ('left','right','both'):
            self.create_service(Trigger,'/planning/recovery/hold/'+side,
                lambda req,res,s=side:self.reset_service(s,req,res),callback_group=self.group)
        self.create_service(Trigger,'/planning/recovery/cancel',self.cancel_service,callback_group=self.group)
        self.create_timer(.25,self.tick,callback_group=self.group)

    def on_output(self,msg):
        try:
            value=json.loads(msg.data)
            if not isinstance(value,dict) or not 0<=time.time()-value['timestamp']<.75:return
            with self.lock:self.output=value;self.output_at=time.monotonic()
        except (ValueError,KeyError,TypeError):pass

    def on_search(self,msg):
        try:
            value=json.loads(msg.data)
            if not 0<=time.time()-value['timestamp']<2:return
            with self.lock:self.search=value;self.search_at=time.monotonic()
        except (ValueError,KeyError,TypeError):pass

    def on_actions(self,action,msg):
        with self.lock:self.action_states[action]={bytes(s.goal_info.goal_id.uuid).hex():s.status for s in msg.status_list}

    def incident(self):
        value=self.output.get('motor_fault_incident') or {}
        return value if isinstance(value,dict) else {}

    def eligible(self,*,home=True):
        fault=self.incident()
        services=('owner_start','gate','mode') + (('home',) if home else ())
        return (not self.busy and time.monotonic()-self.output_at<.75
                and not self.output.get('recovery',{}).get('busy')
                and bool(self.output.get('fault')) and bool(fault.get('id'))
                and not fault.get('blocked_reason')
                and fault.get('side') in ('left','right') and fault.get('motor_id') in range(1,7)
                and fault.get('flags') in (2,16,18) and not self.ledger.attempted(fault['id'])
                and all(self.rpc_clients[k].service_is_ready() for k in services))

    def status(self):
        with self.lock:
            return dict(enabled=self.settings.enabled,available=bool(self.eligible()),busy=self.busy,
                        phase=self.current_phase,message=self.message,incident_id=self.incident_id or self.incident().get('id',''),
                        attempt_id=self.attempt_id,timestamp=time.time())

    def publish(self):self.publisher.publish(String(data=json.dumps(self.status())))

    def status_service(self,request,response):
        response.success=True;response.message=json.dumps(self.status());return response

    def configure(self,request,response):
        try:
            with self.lock:
                self.settings.set_enabled(request.data)
                self.automatic_since=time.time()
                if time.monotonic()-self.output_at<.75:self.ledger.rebase(self.incident().get('id'))
                else:self.ledger.initialized=False
                if not request.data and self.busy:
                    self.cancel_event.set();self.current_phase='CANCELING';self.message='Automatic recovery disabled; stopping recovery without torque OFF'
            response.success=True;self.publish();response.message=json.dumps(self.status())
        except Exception as exc:response.success=False;response.message=str(exc)
        return response

    def begin(self,*,home=True,side='both'):
        with self.lock:
            if not self.eligible(home=home):raise ValueError('No eligible new motor fault, owner unavailable, or this fault was already attempted')
            if not home:
                isolated=self.output.get('isolated_reset_side')
                if isolated!=self.incident()['side'] or side not in ('both',isolated):
                    raise ValueError('No isolated motor ready for reset on the selected arm')
            self.incident_id=self.incident()['id']
            self.attempt_id=self.ledger.begin(self.incident_id)
            self.busy=True;self.cancel_event.clear();self.current_phase='QUIESCING';self.message='Recovery requested; retaining support'
            self.worker=threading.Thread(target=self.run,kwargs={'home':home},daemon=True);self.worker.start()

    def reset_service(self,side,request,response):
        try:
            self.begin(home=False,side=side)
            response.success=True
            response.message='Isolated joint recovery requested. Retaining HOLD without Home.'
        except Exception as exc:response.success=False;response.message=str(exc)
        return response

    def start_service(self,request,response):
        try:self.begin();response.success=True;response.message=json.dumps(self.status())
        except Exception as exc:response.success=False;response.message=str(exc)
        return response

    def cancel_service(self,request,response):
        with self.lock:
            if self.busy:
                self.cancel_event.set();self.current_phase='CANCELING';self.message='Cancel requested; support retained'
        self.publish();response.success=True;response.message=json.dumps(self.status());return response

    def tick(self):
        with self.lock:
            fresh=time.monotonic()-self.output_at<.75
            automatic=fresh and self.ledger.observe(self.incident().get('id'),self.settings.enabled)
            automatic=automatic and self.incident().get('timestamp',0)>self.automatic_since
            if automatic and not self.busy:
                try:self.begin()
                except Exception as exc:self.current_phase='BLOCKED';self.message=str(exc)
        self.publish()

    def phase(self,phase,message):
        with self.lock:
            if self.cancel_event.is_set() and phase in ('QUIESCING','RECOVERING','HOMING'):raise RuntimeError('Recovery canceled')
            self.current_phase=phase;self.message=message
        self.publish()

    def call(self,key,request=None,timeout=3):
        client=self.rpc_clients[key]
        if not client.wait_for_service(timeout_sec=.3):raise RuntimeError(key+' service unavailable')
        future=client.call_async(request or Trigger.Request())
        end=time.monotonic()+timeout
        while rclpy.ok() and not future.done() and time.monotonic()<end:time.sleep(.02)
        if not future.done():raise RuntimeError(key+' acknowledgement unknown; not retried')
        result=future.result()
        if hasattr(result,'success') and not result.success:raise RuntimeError(result.message)
        return result

    def check_cancel(self):
        if self.cancel_event.is_set() or not rclpy.ok():raise RuntimeError('Recovery canceled')

    def fresh_owner(self):
        with self.lock:
            if time.monotonic()-self.output_at>=.75:raise RuntimeError('Motor owner feedback stale')
            return dict(self.output)

    def poll(self,predicate,timeout):
        end=time.monotonic()+timeout
        while time.monotonic()<end:
            self.check_cancel()
            if predicate():return
            time.sleep(.05)
        raise RuntimeError('Recovery stage timed out; no retry')

    def gate(self,op,attempt):
        value=ParameterValue(type=ParameterType.PARAMETER_STRING,string_value=json.dumps({'op':op,'attempt_id':attempt}))
        result=self.call('gate',SetParameters.Request(parameters=[Parameter(name='request',value=value)]))
        if len(result.results)!=1 or not result.results[0].successful:raise RuntimeError(result.results[0].reason if result.results else 'No gate acknowledgement')
        return json.loads(result.results[0].reason)

    def stop_tasks(self):
        self.cancelled_goals={}
        for key,client in self.rpc_clients.items():
            if not key.startswith('cancel:') or not client.service_is_ready():continue
            result=self.call(key,CancelGoal.Request())
            if result.return_code not in (0,1):raise RuntimeError(key+' cancellation rejected')
            self.cancelled_goals[key[7:]]={bytes(g.goal_id.uuid).hex() for g in result.goals_canceling}
        if self.rpc_clients['stop'].service_is_ready():self.call('stop')

    def idle(self,attempt):
        gate=self.gate('status',attempt)
        with self.lock:
            tasks_done=all(all(self.action_states.get(action,{}).get(goal) in (4,5,6) for goal in goals) for action,goals in self.cancelled_goals.items())
            tasks_done=tasks_done and not any(status in (1,2,3) for states in self.action_states.values() for status in states.values())
            search_idle=time.monotonic()-self.search_at<2 and self.search.get('busy') is False
        o=self.fresh_owner()
        return gate['idle'] and not gate['scan_reserved'] and search_idle and tasks_done and not any(o.get('tracking',{}).values())

    def wait_idle(self,attempt):self.poll(lambda:self.idle(attempt),10)
    def await_heartbeat(self):
        # Acknowledged services are separate from the reliable status topic.
        # The owner checks this lease again; a missed heartbeat rejects start.
        self.publish();time.sleep(.3);self.check_cancel()
    def owner(self,op):
        if op=='start':self.check_cancel()
        return self.call('owner_'+op)
    def owner_mode(self,enabled):return self.call('mode',SetBool.Request(data=enabled))
    def home(self):
        self.check_cancel()
        self.home_requested_at=time.time()
        return self.call('home')

    def wait_recovered(self,attempt):
        def done():
            state=self.fresh_owner();recovery=state.get('recovery',{})
            if recovery.get('attempt_id')!=attempt:
                if recovery.get('busy'):raise RuntimeError('Owner recovery attempt mismatch')
                return False  # The service ACK may precede the periodic owner report.
            if recovery.get('phase') in ('FAILED','CANCELED'):raise RuntimeError(recovery.get('message','Motor recovery failed'))
            return recovery.get('phase')=='READY' and recovery.get('homing_allowed') and not state.get('fault')
        self.poll(done,15)

    def wait_home(self,attempt):
        def done():
            self.fresh_owner()
            with self.lock:
                if time.monotonic()-self.search_at>=2:raise RuntimeError('Home worker status stale')
                s=dict(self.search)
            if s.get('timestamp',0)<self.home_requested_at:return False
            if s.get('busy'):return False
            complete=s.get('home_completion',{})
            if s.get('phase')=='HOME_DONE' and complete.get('recovery_attempt_id')==attempt and set(complete.get('sides',[]))=={'left','right'}:return True
            if s.get('phase') in ('FAILED','CANCELED','RECOVERY_REQUIRED'):raise RuntimeError(s.get('detail','Home failed'))
            return False
        self.poll(done,180)

    def cleanup(self,attempt,reserved,succeeded):
        if not reserved:return
        errors=[]
        # Every operation is sent at most once. Unconfirmed cleanup retains
        # the exclusive gate and reports a manual recovery requirement.
        for operation in ([lambda:self.owner_mode(False)] if succeeded else [lambda:self.owner('cancel'),lambda:self.call('stop'),lambda:self.owner_mode(False)]):
            try:operation()
            except Exception as exc:errors.append(str(exc))
        if not errors:
            try:
                # Bounded read-only idle wait, also when Cancel has been set.
                deadline=time.monotonic()+5
                while time.monotonic()<deadline and not self.idle(attempt):time.sleep(.05)
                if not self.idle(attempt):raise RuntimeError('Controllers still busy; recovery reservation retained')
                self.owner('finish')
                if reserved:self.gate('release',attempt)
            except Exception as exc:errors.append(str(exc))
        if errors:raise RuntimeError('Recovery cleanup unconfirmed: '+'; '.join(errors))

    def run(self,*,home=True):
        try:recover_and_home(self,self.attempt_id,home=home)
        except Exception as exc:self.phase('CANCELED' if self.cancel_event.is_set() else 'FAILED',str(exc))
        finally:
            with self.lock:self.busy=False
            self.publish()


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--config',type=Path,default=ROOT/'config/error-recovery.json')
    parser.add_argument('--ledger',type=Path,default=ROOT/'.runtime/planning/error-recovery-attempts.json')
    args=parser.parse_args()
    rclpy.init();node=RecoveryCoordinator(args.config,args.ledger)
    executor=MultiThreadedExecutor(num_threads=4);executor.add_node(node)
    try:executor.spin()
    except KeyboardInterrupt:node.cancel_event.set()
    finally:
        node.cancel_event.set()
        # No torque changes on shutdown. Lost coordinator lease closes motion.
        executor.shutdown(timeout_sec=2);node.destroy_node()
        if rclpy.ok():rclpy.shutdown()

if __name__=='__main__':main()
