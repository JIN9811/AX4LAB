"""Regression: large finite controller target must not latch a global fault.

Run only on the isolated mock test graph, with the Quest adapter disconnected.
"""
import json
import time
import rclpy
from std_msgs.msg import String
from std_srvs.srv import Trigger


def main():
    rclpy.init(); node=rclpy.create_node('large_target_acceptance')
    status={}
    def report(msg):
        status.clear();status.update(json.loads(msg.data))
    node.create_subscription(String,'/vr/status',report,10)
    pub=node.create_publisher(String,'/vr/input',10)
    def spin(duration):
        end=time.monotonic()+duration
        while time.monotonic()<end:rclpy.spin_once(node,timeout_sec=.01)
    def service(name):
        c=node.create_client(Trigger,name);assert c.wait_for_service(timeout_sec=10)
        f=c.call_async(Trigger.Request());rclpy.spin_until_future_complete(node,f,timeout_sec=5)
        assert f.done() and f.result().success,(name,status)
    seq=time.time_ns()
    def packet(side,grip,x):
        nonlocal seq
        seq+=1
        pub.publish(String(data=json.dumps(dict(side=side,seq=seq,timestamp=time.time(),tracking_valid=True,
            grip=grip,trigger=.5,frame='robot',position=[x,0,0],quaternion=[0,0,0,1]))))
    deadline=time.monotonic()+20
    while time.monotonic()<deadline and (not status.get('ik') or any(v is None for v in status['ik'].values())):spin(.1)
    assert status.get('backend')=='mock'
    for side in ('left','right'):packet(side,False,0.)
    spin(.1);service('/vr/reset');service('/vr/arm')
    for side in ('left','right'):packet(side,False,0.)
    spin(.1)
    try:
        for _ in range(10):
            for side in ('left','right'):packet(side,True,0.)
            spin(.02)
        for _ in range(80):
            packet('left',True,1.);packet('right',True,.015)
            spin(.02)
            assert status['mode']=='TELEOP',status
        print('PASS: 1.0m left target error does not latch a global fault; direct IK path remains active')
    finally:
        for side in ('left','right'):packet(side,False,0.)
        spin(.1);service('/vr/reset');node.destroy_node();rclpy.shutdown()

if __name__=='__main__':main()
