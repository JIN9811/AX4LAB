"""Freeze this mock container's TF publisher, leaving fresh joint feedback alive."""
import json
import os
import signal
import subprocess
import time
from pathlib import Path
import rclpy
from rclpy.node import Node
from std_msgs.msg import String
from std_srvs.srv import Trigger


def main():
    assert Path('/.dockerenv').exists(), 'Run only inside the isolated mock container'
    rclpy.init()
    node = Node('tf_stall_acceptance')
    status = {}
    def update(msg):
        status.clear()
        status.update(json.loads(msg.data))
    node.create_subscription(String, '/vr/status', update, 10)
    pub = node.create_publisher(String, '/vr/input', 10)
    seq = int(time.time()*1_000_000)
    def pump(seconds, held=False):
        nonlocal seq
        end = time.monotonic()+seconds
        while time.monotonic()<end:
            seq += 1
            for side in ('left','right'):
                pub.publish(String(data=json.dumps(dict(side=side,seq=seq,timestamp=time.time(),
                    tracking_valid=True,grip=held and side=='left',trigger=0.5,frame='robot',
                    position=[0,0,0],quaternion=[0,0,0,1]))))
            rclpy.spin_once(node,timeout_sec=0.01)
            time.sleep(0.01)
    def service(name):
        client = node.create_client(Trigger,name)
        assert client.wait_for_service(timeout_sec=5)
        future = client.call_async(Trigger.Request())
        rclpy.spin_until_future_complete(node,future,timeout_sec=5)
        assert future.done() and future.result().success, (name,status)
    deadline=time.monotonic()+10
    while not status and time.monotonic()<deadline:
        pump(0.1)
    assert status.get('backend')=='mock', status
    service('/vr/reset')
    pump(0.1)
    service('/vr/arm')
    pump(0.3,True)
    assert status['allowed']['left'], status
    pids = subprocess.check_output(['pgrep','-f','^/opt/ros/jazzy/lib/robot_state_publisher/robot_state_publisher'],text=True).split()
    assert len(pids)==1, pids
    pid = int(pids[0])
    try:
        os.kill(pid,signal.SIGSTOP)
        pump(0.4,True)
        result = dict(status)
        assert result['mode']=='FAULT' and not any(result['allowed'].values()), result
        assert 'transform' in result['reason'].lower(), result
        assert all(age is not None and age<100 for age in result['feedback_age_ms'].values()), result
        Path('evidence/tf-stall.json').write_text(json.dumps(result,indent=2))
        print('Frozen TF with fresh joint feedback: FAULT, both arms held. PASS')
    finally:
        os.kill(pid,signal.SIGCONT)
        pump(0.5)
        service('/vr/reset')
        pump(0.15)
        node.destroy_node()
        rclpy.shutdown()

if __name__=='__main__':
    main()
