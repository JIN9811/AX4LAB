"""Measure freshness/cadence including first-subscription samples; no CAN writes."""
import argparse
import json
import math
import os
import statistics
import time
from pathlib import Path

import rclpy
from sensor_msgs.msg import JointState
from std_msgs.msg import String


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--duration', type=float, default=30.)
    parser.add_argument('--output', type=Path, default=Path(__file__).resolve().parents[1]/'evidence/feedback-timing.json')
    args = parser.parse_args()
    assert os.environ.get('ROS_DOMAIN_ID') == '75', 'Use observation domain75'
    assert args.duration >= 5., 'Use at least five seconds, including discovery'
    rclpy.init()
    node = rclpy.create_node('feedback_timing_acceptance')
    samples, statuses = [], []

    def receive(msg):
        stamp = msg.header.stamp.sec + msg.header.stamp.nanosec/1e9
        samples.append((time.monotonic(), (time.time()-stamp)*1000, list(msg.position)))

    # Deliberately retain a deep receiver queue: catch upstream old samples too.
    node.create_subscription(JointState, '/joint_states', receive, 100)
    node.create_subscription(String, '/hardware_observation/status',
                             lambda msg: statuses.append(json.loads(msg.data)), 10)
    end = time.monotonic()+args.duration
    try:
        while time.monotonic() < end:
            rclpy.spin_once(node, timeout_sec=.05)
        assert len(samples) > 1 and statuses, 'Missing feedback/status'
        ages = sorted(sample[1] for sample in samples)
        gaps = [(b[0]-a[0])*1000 for a,b in zip(samples,samples[1:])]
        result = {'duration_s': args.duration, 'samples': len(samples),
                  'rate_hz': (len(samples)-1)/(samples[-1][0]-samples[0][0]),
                  'age_ms': {'mean': statistics.mean(ages), 'p99': ages[int(len(ages)*.99)], 'max': max(ages)},
                  'max_gap_ms': max(gaps), 'last_status': statuses[-1],
                  'invalid_position_samples': sum(len(s[2]) != 16 or not all(math.isfinite(v) for v in s[2]) for s in samples),
                  'motion_commands_sent': False}
        result['passed'] = (not result['invalid_position_samples'] and
                            min(ages) >= 0 and max(ages) < 100 and
                            result['rate_hz'] >= 90 and
                            all(not s['errors'] and all(v['failures'] == 0 for v in s['stats'].values()) for s in statuses))
        args.output.write_text(json.dumps(result, indent=2)+'\n')
        print(json.dumps(result, indent=2))
        assert result['passed'], 'Feedback timing acceptance failed; see recorded evidence'
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
