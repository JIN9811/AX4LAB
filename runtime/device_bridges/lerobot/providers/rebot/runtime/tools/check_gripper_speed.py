"""Time trigger-driven opening/closing in a separate mock graph (never Quest domain73)."""
import json
import os
from pathlib import Path
import time

import rclpy
from rclpy.node import Node
from sensor_msgs.msg import JointState
from std_msgs.msg import String
from std_srvs.srv import Trigger

assert os.environ.get('ROS_DOMAIN_ID') == '74', 'Run only in the isolated mock test domain74'
rclpy.init()
n = Node('gripper_speed_check')
positions, status, samples = {}, {}, []

def feedback(m):
    positions.update(zip(m.name, m.position))
    stamp = m.header.stamp.sec + m.header.stamp.nanosec / 1e9
    samples.append((stamp, dict(positions)))

def report(m):
    status.clear()
    status.update(json.loads(m.data))

n.create_subscription(JointState, '/joint_states', feedback, 10)
n.create_subscription(String, '/vr/status', report, 10)
pub = n.create_publisher(String, '/vr/input', 10)
seq = time.time_ns()

def spin(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        rclpy.spin_once(n, timeout_sec=.002)

def send(grip, trigger):
    global seq
    for side in ('left', 'right'):
        seq += 1
        pub.publish(String(data=json.dumps(dict(side=side, seq=seq, timestamp=time.time(),
            tracking_valid=True, grip=grip, trigger=trigger, frame='webxr',
            position=[0., 0., 0.], quaternion=[0., 0., 0., 1.]))))

def service(name):
    client = n.create_client(Trigger, name)
    assert client.wait_for_service(timeout_sec=10)
    future = client.call_async(Trigger.Request())
    rclpy.spin_until_future_complete(n, future, timeout_sec=5)
    assert future.result().success, status

spin(2)
assert status.get('backend') == 'mock', status
for _ in range(10):
    send(False, 1.)
    spin(.02)
service('/vr/reset')
service('/vr/arm')
for _ in range(10):
    send(False, 1.)
    spin(.02)
result = {}
names = [f'{s}_gripper_joint{i}' for s in ('left', 'right') for i in (1, 2)]
try:
    # Other acceptance tests can leave fingers half open. Establish the same
    # closed start before timing a full travel in either direction.
    preparation = time.monotonic()
    while any(abs(positions.get(k, float('inf'))) > .0001 for k in names):
        assert time.monotonic()-preparation < 3, 'could not prepare closed gripper'
        send(True, 1.)
        spin(.01)
    for phase, trigger, goal in [('open', 0., .05), ('close', 1., 0.)]:
        begin = time.monotonic()
        reached = {}
        samples.clear()
        while time.monotonic() - begin < 12:
            send(True, trigger)
            spin(.01)
            assert status.get('mode') != 'FAULT', dict(status)
            for name in names:
                if abs(positions.get(name, float('inf')) - goal) <= .001:
                    reached.setdefault(name, time.monotonic() - begin)
            if len(reached) == len(names):
                break
        speeds = []
        for (ta, a), (tb, b) in zip(samples, samples[1:]):
            if tb > ta:
                speeds.extend(abs(b[k] - a[k]) / (tb - ta) for k in names if k in a and k in b)
        # A single 100Hz interval jitters with controller scheduling; retain
        # that raw peak, but evaluate speed over at least four update periods.
        window_speeds = []
        first = 0
        for last in range(len(samples)):
            while first+1 < last and samples[last][0]-samples[first+1][0] >= .04:
                first += 1
            ta, a = samples[first]; tb, b = samples[last]
            if tb-ta >= .04:
                window_speeds.extend(abs(b[k]-a[k])/(tb-ta) for k in names if k in a and k in b)
        result[phase] = dict(time_to_within_1mm_s=reached, max_measured_speed_m_s=max(speeds, default=0.),
                            max_40ms_speed_m_s=max(window_speeds, default=0.))
    send(False, 1.)
    spin(.1)
    held = {k: positions[k] for k in names}
    spin(.4)
    result['release_drift_m'] = max(abs(positions[k] - held[k]) for k in names)
    Path('evidence/gripper-speed.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2), flush=True)
    for phase in ('open', 'close'):
        times = result[phase]['time_to_within_1mm_s']
        assert len(times) == len(names) and max(times.values()) < 1., 'Gripper should traverse 50mm within 1s in mock'
        assert result[phase]['max_40ms_speed_m_s'] <= .21, 'Exceeds official 0.2m/s over40ms (5% sampling tolerance)'
    assert result['release_drift_m'] < 1e-4
finally:
    send(False, 1.)
    spin(.1)
    service('/vr/reset')
    n.destroy_node()
    rclpy.shutdown()
