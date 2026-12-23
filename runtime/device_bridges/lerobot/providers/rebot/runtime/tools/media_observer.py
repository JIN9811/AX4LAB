#!/usr/bin/env python3
"""Subscribe only. No CAN access, ROS publishers, services, or motor control."""
import argparse
import json
import socket
import time
import rclpy
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import JointState
from std_msgs.msg import String


class Observer(Node):
    def __init__(self,path):
        super().__init__('vr_media_observer')
        self.path=path;self.sock=socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM)
        self.sock.setblocking(False)
        self.create_subscription(JointState,'/hardware/joint_states',lambda m:self.joints('state',m),qos_profile_sensor_data)
        self.create_subscription(JointState,'/hardware/accepted_targets',lambda m:self.joints('action',m),qos_profile_sensor_data)
        self.create_subscription(String,'/hardware/output_status',self.health,qos_profile_sensor_data)

    def send(self,data):
        try:self.sock.sendto(json.dumps(data).encode(),self.path)
        except (BlockingIOError,FileNotFoundError,ConnectionRefusedError):pass

    def joints(self,kind,msg):
        if len(msg.name)!=len(msg.position) or len(set(msg.name))!=len(msg.name):return
        now=time.monotonic();ros_now=self.get_clock().now().nanoseconds/1e9
        stamp=msg.header.stamp.sec+msg.header.stamp.nanosec/1e9
        age=ros_now-stamp
        if not 0<=age<=.2:return
        self.send({'kind':kind,'time':now-age,'values':dict(zip(msg.name,msg.position))})

    def health(self,msg):
        data=json.loads(msg.data);age=time.time()-data.get('timestamp',0)
        if not 0<=age<=.6:return
        data['kind']='health';self.send(data)


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--socket',required=True);a=p.parse_args()
    rclpy.init();node=Observer(a.socket)
    try:rclpy.spin(node)
    except (KeyboardInterrupt,rclpy.executors.ExternalShutdownException):pass
    finally:
        node.sock.close();node.destroy_node()
        if rclpy.ok():rclpy.shutdown()

if __name__=='__main__':main()
