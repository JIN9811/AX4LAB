"""Publish measured dual-RS positions only. Never subscribes to robot commands."""
import argparse
import json
import threading
import time
from pathlib import Path

import rclpy
from rclpy.node import Node
from sensor_msgs.msg import JointState
from std_msgs.msg import String
from rebot_vr_mock.hardware_observation import PositionReader, positions_to_joints, resolve_channels

from rebot_vr_mock.side_identity import ADAPTER_SERIALS as SERIALS


class Observer(Node):
    def __init__(self, channels):
        super().__init__('rs_read_only_observer')
        self.channels = channels
        self.stopping = threading.Event()
        self.lock = threading.Lock()
        self.samples = {}
        self.errors = {}
        self.stats = {side: {'reads': 0, 'failures': 0, 'max_read_ms': 0.} for side in channels}
        self.last_published = {}
        self.count = 0
        # A newly discovered subscriber needs the latest measured pose, not a
        # reliable backlog of ten 100 Hz samples (about 100 ms at startup).
        self.publisher = self.create_publisher(JointState, '/joint_states', 1)
        self.status = self.create_publisher(String, '/hardware_observation/status', 1)
        self.threads = [threading.Thread(target=self.poll, args=(side, channel), daemon=True)
                        for side, channel in channels.items()]
        for thread in self.threads:
            thread.start()
        self.create_timer(.002, self.publish)
        self.create_timer(1., self.publish_status)
        self.get_logger().info(f'READ ONLY: {channels}; parallel 0x7019 queries, target 100 Hz per arm; no actuation endpoints')

    def poll(self, side, channel):
        reader = None
        try:
            reader = PositionReader(channel)
            while not self.stopping.is_set():
                start = time.monotonic()
                stamp = self.get_clock().now().nanoseconds
                try:
                    raw = reader.read()
                    with self.lock:
                        elapsed = time.monotonic() - start
                        self.samples[side] = (start, stamp, raw, elapsed)
                        self.stats[side]['reads'] += 1
                        self.stats[side]['max_read_ms'] = max(self.stats[side]['max_read_ms'], elapsed*1000)
                        self.errors.pop(side, None)
                except Exception as exc:
                    with self.lock:
                        self.samples.pop(side, None)
                        self.errors[side] = str(exc)
                        self.stats[side]['failures'] += 1
                self.stopping.wait(max(0., .01 - (time.monotonic() - start)))
        except Exception as exc:
            with self.lock:
                self.samples.pop(side, None)
                self.errors[side] = str(exc)
        finally:
            if reader is not None:
                reader.close()

    def publish(self):
        with self.lock:
            samples = dict(self.samples)
        if set(samples) != {'left', 'right'}:
            return
        if any(time.monotonic() - s[0] > .1 for s in samples.values()):
            return
        if any(self.last_published.get(side) == sample[0] for side, sample in samples.items()):
            return
        msg = JointState()
        # Earliest query start: never re-stamp an old reading as newly measured.
        stamp = min(s[1] for s in samples.values())
        msg.header.stamp.sec, msg.header.stamp.nanosec = divmod(stamp, 1_000_000_000)
        for side in ('left', 'right'):
            names, positions = positions_to_joints(side, samples[side][2])
            msg.name.extend(names)
            msg.position.extend(positions)
        # Velocity/effort remain empty: not measured by this position-only probe.
        self.publisher.publish(msg)
        self.last_published = {side: sample[0] for side, sample in samples.items()}
        self.count += 1

    def publish_status(self):
        with self.lock:
            samples, errors = dict(self.samples), dict(self.errors)
            stats = {side: dict(value) for side, value in self.stats.items()}
        state = {'read_only': True, 'channels': self.channels, 'published': self.count,
                 'errors': errors, 'stats': stats, 'arms': {side: {'raw_motor_rad': sample[2],
                 'age_ms': (time.monotonic()-sample[0])*1000, 'read_ms': sample[3]*1000}
                 for side, sample in samples.items()}}
        self.status.publish(String(data=json.dumps(state)))

    def close(self):
        self.stopping.set()
        for thread in self.threads:
            thread.join(timeout=2.)
        self.destroy_node()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--left-serial', default=SERIALS['left'])
    parser.add_argument('--right-serial', default=SERIALS['right'])
    args = parser.parse_args()
    channels = resolve_channels({'left': args.left_serial, 'right': args.right_serial})
    rclpy.init()
    node = Observer(channels)
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.close()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
