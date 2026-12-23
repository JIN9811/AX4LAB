#!/usr/bin/env python3
"""One local LeRobot session -> existing ROS motor owner. Never opens CAN."""
import argparse
import fcntl
import json
import math
import os
from pathlib import Path
import socket
import threading
import time
import rclpy
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import JointState
from std_msgs.msg import String
from std_srvs.srv import Trigger
from rcl_interfaces.srv import SetParametersAtomically
from rcl_interfaces.msg import Parameter, ParameterValue, ParameterType
from rebot_vr_mock.lerobot_contract import JOINT_NAMES, ACTION_NAMES, ReferenceExchange
from rebot_vr_mock.side_identity import SIDE_SCHEMA
from rebot_vr_mock.recording_buttons import RecordingButtons


class Broker(Node):
    def __init__(self,path):
        super().__init__('lerobot_vr_broker')
        self.path=Path(path);self.lock=threading.Lock();self.exchange=ReferenceExchange()
        self.record_buttons=RecordingButtons()
        self.create_subscription(String,'/vr/input',self.record_input,qos_profile_sensor_data)
        self.measured=None;self.health=None;self.stopping=threading.Event();self.sent=0
        self.synchronized=False;self.reference_since=float('inf');self.pose_sync=None;self.sync_generation=None
        self.create_subscription(JointState,'/joint_states',self.reference,qos_profile_sensor_data)
        self.create_subscription(JointState,'/hardware/joint_states',self.observe,qos_profile_sensor_data)
        self.create_subscription(String,'/hardware/output_status',self.status,qos_profile_sensor_data)
        self.create_subscription(String,'/vr/status',self.vr_status,qos_profile_sensor_data)
        self.output=self.create_publisher(JointState,'/lerobot/targets',1)
        self.scale_client=self.create_client(SetParametersAtomically,'/vr_supervisor/set_parameters_atomically')
        self.hold=self.create_client(Trigger,'/hardware/hold')
        self.reset=self.create_client(Trigger,'/vr/reset')
        self.sync=self.create_client(Trigger,'/vr/synchronize')
        self.complete_sync=self.create_client(Trigger,'/vr/complete_sync')
        self.server=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
        self.path.unlink(missing_ok=True);self.server.bind(str(self.path));os.chmod(self.path,0o600)
        self.server.listen(2);self.server.settimeout(.2)
        self.thread=threading.Thread(target=self.serve,daemon=True);self.thread.start()

    def record_input(self,msg):
        try:
            packet=json.loads(msg.data)
            with self.lock:self.record_buttons.feed(packet,time.time(),time.monotonic())
        except (ValueError,TypeError,AttributeError):pass

    def decode(self,msg):
        if len(msg.name)!=len(msg.position) or len(set(msg.name))!=len(msg.name):raise ValueError('invalid joint state')
        values=dict(zip(msg.name,msg.position))
        stamp=msg.header.stamp.sec+msg.header.stamp.nanosec/1e9
        age=self.get_clock().now().nanoseconds/1e9-stamp
        if not 0<=age<=.1:raise ValueError('stale source')
        return {key:values[joint] for joint,key in zip(JOINT_NAMES,ACTION_NAMES)},time.monotonic()-age,stamp

    def reference(self,msg):
        try:
            action,stamp,ros_stamp=self.decode(msg)
            with self.lock:
                if self.synchronized and stamp>=self.reference_since:
                    self.exchange.update(action,stamp,ros_stamp)
        except (ValueError,KeyError):pass

    def observe(self,msg):
        try:
            values,stamp,_=self.decode(msg)
            with self.lock:self.measured=(stamp,values)
        except (ValueError,KeyError):pass

    def status(self,msg):
        try:
            data=json.loads(msg.data)
            if not 0<=time.time()-data['timestamp']<=.6:return
            with self.lock:self.health=(time.monotonic(),data)
        except (ValueError,KeyError,TypeError):pass

    def request_hold(self):
        # Asynchronous requests; source expiry independently stops new motion.
        for client in (self.hold,self.reset):
            if client.service_is_ready():client.call_async(Trigger.Request())

    def vr_status(self,msg):
        try:
            data=json.loads(msg.data)
            if data.get('backend')!='mock' or data.get('side_schema')!=SIDE_SCHEMA:return
            with self.lock:self.pose_sync=(time.monotonic(),data['pose_sync'])
        except (ValueError,KeyError,TypeError):pass

    def invalidate(self):
        with self.lock:
            had_control=self.synchronized or self.sync_generation is not None
            self.record_buttons.end()
            self.synchronized=False;self.reference_since=float('inf');self.sync_generation=None;self.exchange.clear()
            return had_control

    def call_service(self,client,deadline):
        """Socket worker waits for ACK; the ROS executor remains free to run."""
        while not client.service_is_ready():
            if self.stopping.is_set() or time.monotonic()>=deadline:
                raise ValueError(f'{client.srv_name}: service unavailable for pose synchronization')
            time.sleep(.01)
        future=client.call_async(Trigger.Request())
        while not future.done():
            if self.stopping.is_set() or time.monotonic()>=deadline:
                future.cancel()
                raise ValueError(f'{client.srv_name}: synchronization service timeout')
            time.sleep(.01)
        response=future.result()
        if response is None or not response.success:
            raise ValueError(f'{client.srv_name}: '+(response.message if response else 'no response'))
        return response

    def synchronize(self):
        self.invalidate()
        deadline=time.monotonic()+6.
        try:
            self.command({'op':'status'})  # Check the current motor owner first.
            self.call_service(self.hold,deadline)
            self.call_service(self.reset,deadline)
            result=self.call_service(self.sync,deadline)
            generation=json.loads(result.message)['generation']
            while time.monotonic()<deadline and not self.stopping.is_set():
                with self.lock:sample=self.pose_sync
                if sample and time.monotonic()-sample[0]<=.5 and sample[1]['generation']==generation:
                    state=sample[1]
                    if state['state']=='failed':raise ValueError('pose synchronization failed: '+state['error'])
                    if state['state']=='ready':break
                time.sleep(.01)
            else:raise ValueError('virtual controller synchronization acknowledgement timed out')
            self.command({'op':'observe'})
            self.sync_generation=generation
            return {'synchronized':False,**state}
        except Exception:
            self.invalidate();self.request_hold()
            raise

    def activate(self):
        try:
            if self.sync_generation is None:raise ValueError('pose synchronization required before activation')
            self.command({'op':'observe'})
            deadline=time.monotonic()+3.
            response=self.call_service(self.complete_sync,deadline)
            if json.loads(response.message)['generation']!=self.sync_generation:
                raise ValueError('pose synchronization generation changed')
            # Discard queued samples predating the controller ACK / HOLD setup.
            with self.lock:
                self.exchange.clear();self.reference_since=time.monotonic();self.synchronized=True
            while time.monotonic()<deadline and not self.stopping.is_set():
                with self.lock:ready=self.exchange.latest is not None
                if ready:return {'synchronized':True,'generation':self.sync_generation}
                time.sleep(.01)
            raise ValueError('no fresh virtual reference after synchronization')
        except Exception:
            self.invalidate();self.request_hold()
            raise

    def set_translation_scale(self, value, name='translation_scale'):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0.5 <= value <= 5.0:
            raise ValueError(f'{name} must be between 0.5 and 5.0')
        client=self.scale_client
        # The local broker socket can be ready before DDS discovers parameters.
        if not client.wait_for_service(timeout_sec=5.):
            raise ValueError(f'{name}: VR supervisor parameter service not discovered within 5 seconds')
        request=SetParametersAtomically.Request(parameters=[Parameter(name=name,
            value=ParameterValue(type=ParameterType.PARAMETER_DOUBLE, double_value=float(value)))])
        future=client.call_async(request);deadline=time.monotonic()+2.
        while not future.done():
            if self.stopping.is_set() or time.monotonic()>=deadline:
                future.cancel();raise ValueError(f'{name} service timeout')
            time.sleep(.01)
        result=future.result()
        if result is None or not result.result.successful:
            raise ValueError(result.result.reason if result else f'{name}: no response')
        return {name:float(value)}

    def command(self,req):
        op=req.get('op');now=time.monotonic()
        if op=='translation_scale':
            return self.set_translation_scale(req.get('value'),name=op)
        if op=='hold':self.invalidate();self.request_hold();return {'held':True}
        if op=='synchronize':return self.synchronize()
        if op=='activate':return self.activate()
        with self.lock:
            if op=='record_begin':
                self.record_buttons.begin(req.get('segment'),now)
                return {'recording_controls':True}
            if op=='record_poll':return {'control':self.record_buttons.poll(req.get('segment'),now)}
            if op=='record_end':
                self.record_buttons.end(req.get('segment'))
                return {'recording_controls':False}
            if self.health is None or not 0<=now-self.health[0]<=.6:raise ValueError('motor owner status missing/stale')
            h=self.health[1]
            if h.get('controller_running') is False:raise ValueError('motor owner status missing/stale')
            if h.get('side_schema')!=SIDE_SCHEMA or h.get('input_source')!='lerobot':
                raise ValueError('motor owner must use v2 names and LeRobot input exclusively')
            if op=='status':
                h=dict(h)
                age=h.get('reference_age_ms')
                if age is None or not math.isfinite(age):h['reference_age_ms']=None
                return {'hardware':h,'sent':self.sent,'synchronized':self.synchronized}
            if h.get('fault'):raise ValueError('motor owner fault: '+h['fault'])
            if op in ('action','send') and not self.synchronized:
                raise ValueError('measured-pose synchronization required before control')
            if op=='action':return self.exchange.issue(now)
            if op=='observe':
                if self.measured is None or not 0<=now-self.measured[0]<=.1:raise ValueError('measured joints stale')
                return {'observation':self.measured[1],'state_time':self.measured[0]}
            if op=='send':
                result=self.exchange.accept(req.get('ticket'),req.get('action',{}),now)
                msg=JointState();stamp=result['stamp'];ns=round(stamp*1e9)
                msg.header.stamp.sec=ns//1000000000;msg.header.stamp.nanosec=ns%1000000000
                msg.name=list(JOINT_NAMES);msg.position=[result['action'][n] for n in ACTION_NAMES]
                self.output.publish(msg);self.sent+=1
                return {'action':result['action'],'sent':self.sent}
            raise ValueError('unknown broker command')

    def serve(self):
        while not self.stopping.is_set():
            try:conn,_=self.server.accept()
            except socket.timeout:continue
            except OSError:break
            # Connecting to read status or observations does not own the motors.
            # synchronize() establishes HOLD before accepting control.
            try:
                with conn:
                    conn.settimeout(.25);buffer=b''
                    while not self.stopping.is_set():
                        try:block=conn.recv(8192)
                        except socket.timeout:continue
                        if not block:break
                        buffer+=block
                        if len(buffer)>32768:raise ValueError('request too large')
                        while b'\n' in buffer:
                            line,buffer=buffer.split(b'\n',1)
                            try:reply={'ok':True,'result':self.command(json.loads(line))}
                            except (ValueError,KeyError,TypeError) as exc:reply={'ok':False,'error':str(exc)}
                            conn.sendall(json.dumps(reply,allow_nan=False).encode()+b'\n')
            except (OSError,ValueError):pass
            finally:
                if self.invalidate():
                    self.request_hold()

    def close(self):
        self.stopping.set();self.server.close();self.thread.join(2);self.path.unlink(missing_ok=True)


def main():
    p=argparse.ArgumentParser();p.add_argument('--socket',required=True);args=p.parse_args()
    path=Path(args.socket);path.parent.mkdir(parents=True,exist_ok=True)
    with path.with_suffix('.lock').open('w') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        rclpy.init();node=Broker(path)
        try:rclpy.spin(node)
        except (KeyboardInterrupt,rclpy.executors.ExternalShutdownException):pass
        finally:
            node.close();node.destroy_node()
            if rclpy.ok():rclpy.shutdown()

if __name__=='__main__':main()
