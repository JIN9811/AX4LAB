#!/usr/bin/env python3
"""Isolated GenericSystem/JTC regression. Publishes synthetic encoder feedback.

Run only in a network-isolated container, never alongside the real graph:
source install/setup.bash && python3 tools/check_pose_sync.py
No motor owner, CAN devices, cameras, Quest input or torque service is started.
"""
import json
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import threading
import time
import rclpy
from rclpy.executors import SingleThreadedExecutor
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import JointState
from std_msgs.msg import String
from std_srvs.srv import Trigger
from lerobot_broker import Broker
from rebot_vr_mock.lerobot_contract import ACTION_NAMES
from rebot_vr_mock.side_identity import SIDE_SCHEMA


def wait_for(predicate,timeout=15.):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        if predicate():return
        time.sleep(.02)
    raise AssertionError('condition timed out')


class Encoders(Node):
    def __init__(self):
        super().__init__('synthetic_encoders')
        self.values={};self.virtual={};self.outputs=[];self.feedback=True
        for side in ('left','right'):
            names=[f'{side}_joint{i}' for i in range(1,7)]+[f'{side}_gripper_joint{i}' for i in (1,2)]
            self.values.update(zip(names,[.2,.3,.2,.1,.2,.1,.02,.0286]))
        self.measured=self.create_publisher(JointState,'/hardware/joint_states',1)
        self.health=self.create_publisher(String,'/hardware/output_status',1)
        self.create_subscription(JointState,'/joint_states',self.state,qos_profile_sensor_data)
        self.create_subscription(JointState,'/lerobot/targets',self.outputs.append,qos_profile_sensor_data)
        self.create_service(Trigger,'/hardware/hold',self.hold)
        self.create_timer(.02,self.publish)

    def hold(self,req,res):
        res.success=True;res.message='Synthetic HOLD acknowledged';return res

    def state(self,msg):self.virtual=dict(zip(msg.name,msg.position))

    def publish(self):
        if self.feedback:
            msg=JointState();msg.header.stamp=self.get_clock().now().to_msg()
            msg.name=list(self.values);msg.position=list(self.values.values());self.measured.publish(msg)
        self.health.publish(String(data=json.dumps(dict(timestamp=time.time(),side_schema=SIDE_SCHEMA,
            input_source='lerobot',controller_running=True,fault=''))))


def main():
    if os.environ.get('REBOT_ISOLATED_SYNC_TEST')!='1':
        raise SystemExit('Use the documented network-isolated container; this is synthetic feedback.')
    with tempfile.TemporaryDirectory(prefix='pose-sync-') as tmp:
        log=open(Path(tmp)/'graph.log','w+')
        graph=subprocess.Popen(['ros2','launch','rebot_vr_mock','mock.launch.py','rviz:=false'],
                               stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
        rclpy.init();encoders=Encoders();broker=Broker(Path(tmp)/'broker.sock')
        executor=SingleThreadedExecutor();executor.add_node(encoders);executor.add_node(broker)
        thread=threading.Thread(target=executor.spin,daemon=True);thread.start()
        try:
            wait_for(lambda:len(encoders.virtual)==16 and broker.pose_sync and broker.health,40.)
            for target in (.2,.45):
                # Keep the same graph/controller alive while the real pose changes.
                for side in ('left','right'):encoders.values[f'{side}_joint1']=target
                wait_for(lambda:broker.measured and abs(broker.measured[1]['left_joint1.pos']-target)<1e-9)
                result=broker.command({'op':'synchronize'})
                assert result['state']=='ready' and not broker.synchronized
                assert broker.exchange.latest is None
                for name,value in encoders.values.items():
                    assert abs(encoders.virtual[name]-value)<1e-4,(name,encoders.virtual[name],value)
                previous=len(encoders.outputs)
                try:broker.command({'op':'action'})
                except ValueError:pass
                else:raise AssertionError('action escaped before activation')
                assert len(encoders.outputs)==previous
                broker.command({'op':'activate'})
                action=broker.command({'op':'action'})
                for name in ACTION_NAMES:assert abs(action['action'][name]-encoders.values[name[:-4]])<1e-4
                broker.command({'op':'send',**action})
                wait_for(lambda:len(encoders.outputs)==previous+1)
                broker.command({'op':'hold'})
                assert not broker.synchronized and broker.exchange.latest is None
            encoders.feedback=False;time.sleep(.2)
            try:broker.command({'op':'synchronize'})
            except ValueError as exc:assert 'stale' in str(exc),str(exc)
            else:raise AssertionError('stale measured feedback was accepted')
            assert not broker.synchronized and broker.sent==2
            print('PASS: real GenericSystem/JTC startup + live reconnect reseeded all 16 virtual joints; '
                  'output blocked until ACK/activation; stale measurements refused. No real motor process.',flush=True)
        except BaseException:
            log.flush();log.seek(0);print(log.read()[-10000:],flush=True)
            raise
        finally:
            broker.close();executor.shutdown();thread.join(2)
            broker.destroy_node();encoders.destroy_node();rclpy.shutdown()
            os.killpg(graph.pid,signal.SIGINT)
            try:graph.wait(10)
            except subprocess.TimeoutExpired:os.killpg(graph.pid,signal.SIGKILL);graph.wait()
            log.close()


if __name__=='__main__':main()
