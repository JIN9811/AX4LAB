"""Read-only startup verification. Run before any user/test motion."""
import json
import time
from pathlib import Path
import rclpy
from sensor_msgs.msg import JointState


def main():
    rclpy.init()
    node = rclpy.create_node('official_home_acceptance')
    samples = []
    node.create_subscription(JointState, '/joint_states',
        lambda msg: samples.append(dict(zip(msg.name, msg.position))), 10)
    deadline = time.monotonic()+10
    while len(samples)<100 and time.monotonic()<deadline:
        rclpy.spin_once(node, timeout_sec=.05)
    assert len(samples)>=100, 'No sustained joint feedback'
    names = [f'{side}_joint{i}' for side in ('left','right') for i in range(1,7)]
    assert all(all(name in sample and abs(sample[name])<1e-9 for name in names) for sample in samples), 'Robot is not at official home'
    result = {'samples':len(samples),'arm_positions_rad':{name:samples[-1][name] for name in names},'motion_commanded':False}
    Path('evidence/official-home.json').write_text(json.dumps(result,indent=2))
    print('PASS: 100 samples, both arms at official zero; no motion commands sent')
    node.destroy_node();rclpy.shutdown()

if __name__=='__main__':main()
