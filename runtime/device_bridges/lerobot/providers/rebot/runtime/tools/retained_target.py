"""Latest accepted joint target for motion boundaries. Never sends a command."""
import threading
import time


class TargetReceiver:
    """Receive latest-value motor targets outside the planning executor."""

    def __init__(self, context, callback):
        import rclpy
        from rclpy.executors import SingleThreadedExecutor
        from rclpy.qos import QoSProfile, ReliabilityPolicy
        from sensor_msgs.msg import JointState

        self.node = rclpy.create_node('grasp_search_feedback', context=context,
                                       enable_rosout=False, start_parameter_services=False)
        self.executor = SingleThreadedExecutor(context=context)
        try:
            qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT)
            self.node.create_subscription(JointState, '/hardware/accepted_targets', callback, qos)
            self.executor.add_node(self.node)
            self.thread = threading.Thread(target=self._spin, name='accepted-targets', daemon=True)
            self.thread.start()
        except BaseException:
            self.executor.shutdown()
            self.node.destroy_node()
            raise

    def _spin(self):
        from rclpy.executors import ExternalShutdownException, ShutdownException
        try:
            self.executor.spin()
        except (ExternalShutdownException, ShutdownException):
            pass

    def close(self):
        self.executor.shutdown(timeout_sec=2.)
        self.thread.join(timeout=2.)
        if self.thread.is_alive():
            raise RuntimeError('Timed out stopping joint feedback receiver')
        self.node.destroy_node()


def fresh_target(node, max_age=.25):
    """Let the ROS subscription catch up without using an expired target."""
    changed = getattr(node, 'pick_target_changed', None)
    deadline = time.monotonic() + .5
    while True:
        if changed is not None:
            changed.clear()
            if node.stop_event.is_set():
                raise RuntimeError('Canceled')
        snapshot = node.pick_held
        now = time.monotonic()
        if snapshot and 0 <= now - snapshot[0] <= max_age:
            return snapshot
        if changed is None or now >= deadline:
            return None
        changed.wait(min(.05, deadline - now))
