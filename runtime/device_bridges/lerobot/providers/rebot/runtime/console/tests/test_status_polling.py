"""A delayed status reply must not permanently disconnect a finished task."""
import json
import threading
import time
from types import SimpleNamespace as N

from rclpy.task import Future
from test_recovery_ros import load_adapter


class StatusTransport:
    def __init__(self, ready=True):
        self.ready = ready
        self.pending = []

    def service_is_ready(self):
        return self.ready

    def call_async(self, request):
        future = Future()
        self.pending.append(future)
        return future

    def remove_pending_request(self, future):
        self.pending.remove(future)


def test_poll_recovers_after_timeout_and_accepts_idle_result():
    module = load_adapter()
    rt = module.RosRuntime.__new__(module.RosRuntime)
    rt.mode = 'simulation'
    rt.lock = threading.RLock()
    rt.requests = {}
    rt._grasp_change_pending = lambda: False
    rt.pending_recovery_status = rt.pending_record_status = None
    rt.recovery_status = lambda: {'pending': False, 'available': True}
    rt.teaching_status = lambda: {'pending': False, 'unknown': False}
    rt.recording = N(needs_reconcile=False)
    rt.record_status_client = StatusTransport(False)
    rt.info_client = StatusTransport()
    rt.states_client = rt.trajectories_client = StatusTransport(False)
    rt.pending_states = rt.pending_trajectories = None
    rt.states_sent = rt.trajectories_sent = rt.state_time = rt.trajectory_time = 0.
    rt.info = {'busy': True}
    rt.info_time = rt.info_sent = time.monotonic() - 20
    old = rt.pending_info = rt.info_client.call_async(None)
    rt._poll()
    current = rt.pending_info
    assert current is not old, 'Timed-out ROS futures must be replaced, not left cancelled'
    assert old not in rt.info_client.pending
    current.set_result(N(success=True, message=json.dumps({'busy': False, 'ready': True})))
    assert rt.info == {'busy': False, 'ready': True}
    assert time.monotonic() - rt.info_time < .1
