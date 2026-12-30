"""DDS-only child; input is local serialized telemetry, never motor commands."""
import argparse
import ctypes
import os
import signal
import socket
from feedback_cpus import bind_feedback_publisher
import rclpy
from rclpy.serialization import deserialize_message
from sensor_msgs.msg import JointState
from std_msgs.msg import String


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--fd',type=int,required=True)
    p.add_argument('--parent',type=int,required=True);args=p.parse_args()
    # Do not leave a stale publisher after abrupt owner termination.
    if ctypes.CDLL(None).prctl(1,signal.SIGKILL,0,0,0)!=0:raise RuntimeError('Cannot set publisher parent-death signal')
    if os.getppid()!=args.parent:return
    pipe=socket.socket(fileno=args.fd)
    bind_feedback_publisher()
    rclpy.init();node=rclpy.create_node('rs_motor_telemetry')
    channels={b'q':(JointState,'/hardware/joint_states'),b'a':(JointState,'/hardware/accepted_targets'),
              b's':(String,'/hardware/output_status'),b'c':(String,'/hardware/gripper_contact'),
              b't':(String,'/hardware/joint_torque')}
    publishers={key:node.create_publisher(kind,topic,1) for key,(kind,topic) in channels.items()}
    pipe.send(b'ready')
    try:
        while rclpy.ok():
            pipe.settimeout(.1)
            try:packet=pipe.recv(65536)
            except socket.timeout:continue
            packets=[packet];pipe.setblocking(False)
            for _ in range(63):
                try:packet=pipe.recv(65536)
                except BlockingIOError:break
                packets.append(packet)
            pending={};contacts=[]
            for packet in packets:
                key,data=packet[:1],packet[1:]
                if key==b'c':contacts.append((key,data))
                else:pending[key]=data
            # State is replaceable; a contact notification is a one-shot event.
            for key,data in list(pending.items())+contacts:
                if not rclpy.ok():break
                if key in channels:
                    try:publishers[key].publish(deserialize_message(data,channels[key][0]))
                    except RuntimeError:
                        # ROS may shut down between the context check and publish.
                        if rclpy.ok():raise
                        break
    except KeyboardInterrupt:pass
    finally:
        pipe.close();node.destroy_node()
        if rclpy.ok():rclpy.shutdown()


if __name__=='__main__':main()
