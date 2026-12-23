"""The receiver may hold the GIL; the motor process must keep running."""
import ctypes
import os
import signal
import time
import threading
from pathlib import Path


def test_native_gil_stall_is_reproduced_in_old_thread_worker():
    from rebot_vr_mock.latest_telemetry import LatestTelemetry
    gate=threading.Event();entered=threading.Event();worker=LatestTelemetry()
    def block():
        entered.set();gate.wait();ctypes.PyDLL(None).usleep(200000)
    try:
        worker.submit('state',block);assert entered.wait(1)
        start=time.monotonic();gate.set();time.sleep(.01)
        assert time.monotonic()-start>.18
    finally:gate.set();worker.close()


def test_blocked_child_cannot_block_producer_and_shutdown_is_bounded():
    from rebot_vr_mock.process_telemetry import ProcessTelemetry
    peer=Path(__file__).parents[1]/'tools/telemetry_publisher.py'
    worker=ProcessTelemetry(peer)
    try:
        worker.wait_ready(8)
        os.kill(worker.pid,signal.SIGSTOP)
        # Detailed first-fault status can exceed a small 8KiB socket buffer.
        assert worker.send('status',b'x'*65535)
        start=time.monotonic()
        for i in range(500):worker.send('states',b'x'*2048)
        assert time.monotonic()-start<.1
        assert worker.snapshot()['dropped']>0
        start=time.monotonic();worker.close(timeout=.2)
        assert time.monotonic()-start<1
        assert worker.process.poll() is not None
        assert not worker.send('states',b'x')
    finally:worker.close(timeout=.2)


def test_ros_delivery_preserves_state_stamp_and_both_contact_events():
    import json
    import rclpy
    from sensor_msgs.msg import JointState
    from std_msgs.msg import String
    from rebot_vr_mock.process_telemetry import ProcessTelemetry
    rclpy.init();node=rclpy.create_node('telemetry_delivery_test');seen=[];contacts=[]
    node.create_subscription(JointState,'/hardware/joint_states',seen.append,10)
    node.create_subscription(String,'/hardware/gripper_contact',lambda m:contacts.append(json.loads(m.data)['side']),10)
    worker=ProcessTelemetry(Path(__file__).parents[1]/'tools/telemetry_publisher.py')
    try:
        worker.wait_ready()
        end=time.monotonic()+3
        while node.count_publishers('/hardware/joint_states')!=1 and time.monotonic()<end:rclpy.spin_once(node,timeout_sec=.02)
        time.sleep(.1)
        os.kill(worker.pid,signal.SIGSTOP)
        msg=JointState();msg.header.stamp.sec=123;msg.name=['left_joint1'];msg.position=[.25]
        worker.publisher('states').publish(msg)
        for side in ('left','right'):worker.publisher('contact').publish(String(data=json.dumps(dict(side=side))))
        os.kill(worker.pid,signal.SIGCONT)
        end=time.monotonic()+2
        while (not seen or len(contacts)<2) and time.monotonic()<end:rclpy.spin_once(node,timeout_sec=.02)
        assert seen and seen[-1].header.stamp.sec==123 and list(seen[-1].position)==[.25]
        assert sorted(contacts)==['left','right']
    finally:worker.close();node.destroy_node();rclpy.shutdown()
