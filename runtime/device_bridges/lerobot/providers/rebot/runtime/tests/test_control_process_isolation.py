"""Real Pinocchio and DDS processes, simulated CAN, isolated ROS domain only."""
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import uuid
import pytest
from test_no_bulk_release import node,assert_no_release

NAME='control-gravity-test-'+uuid.uuid4().hex
ROOT=Path(__file__).parents[1]


@pytest.mark.parametrize('node',[{'preserve_planning_support':True,'gravity_compensation':True,
    'isolated_telemetry':True,'gravity_ipc_address':NAME}],indirect=True)
def test_display_stall_preserves_control_and_gravity_loss_retains_torque(node):
    n=node
    assert getattr(n,'telemetry_process',None) is not None
    gravity=subprocess.Popen([sys.executable,str(ROOT/'tools/gravity_feedforward.py'),'--ipc-address',NAME])
    def ticks(seconds):
        end=time.monotonic()+seconds;gaps=[];last=time.monotonic()
        while time.monotonic()<end:
            now=time.monotonic();gaps.append(now-last);last=now;n.tick();time.sleep(.02)
        return gaps
    try:
        # No physical devices: reader/motor handles all come from the fixture.
        n.start_motors()
        end=time.monotonic()+8
        while not n.gravity_ready() and time.monotonic()<end:
            n.tick();time.sleep(.02)
        assert n.gravity_ready() and not n.fault
        held={s:list(x.target) for s,x in n.sessions.items()}
        os.kill(n.telemetry_process.pid,signal.SIGSTOP)
        gaps=ticks(.45)
        assert max(gaps)<.1
        assert n.gravity_ready() and not n.fault
        for side in held:assert n.sessions[side].target==held[side]
        assert_no_release(n)
        os.kill(n.telemetry_process.pid,signal.SIGCONT)
        ticks(.1)
        # Real gravity loss still stops new motion at the unchanged 100ms guard.
        os.kill(gravity.pid,signal.SIGSTOP)
        before={s:list(x.feedforward) for s,x in n.sessions.items()}
        ticks(.3)
        assert not n.fault and not n.hold_requested
        assert not n.gravity_ready() and set(n.gravity_waiting)=={'left','right'}
        for side in held:assert n.sessions[side].feedforward==before[side]
        assert_no_release(n)
        os.kill(gravity.pid,signal.SIGCONT)
        ticks(.15)
        assert n.gravity_ready() and not n.gravity_waiting and not n.fault
        assert_no_release(n)
    finally:
        os.kill(n.telemetry_process.pid,signal.SIGCONT)
        if gravity.poll() is None:
            os.kill(gravity.pid,signal.SIGCONT);gravity.terminate();gravity.wait(timeout=5)
