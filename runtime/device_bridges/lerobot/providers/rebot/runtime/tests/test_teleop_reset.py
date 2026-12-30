"""Exercise the native CLI protocol without a motor bus or ROS."""
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
import time
import uuid

import pytest

from rebot_vr_mock.teleop_reset import TeleopReset, request_reset


class Drive:
    def __init__(self, mid, mode, flags, age=.002):
        self.mid, self.mode, self.flags, self.age = mid, mode, flags, age
        self.seq = 1
        self.clears = 0

    def get_state_snapshot(self):
        cid = 2 << 24 | self.mode << 22 | self.flags << 16 | self.mid << 8 | 0xfd
        return SimpleNamespace(state=SimpleNamespace(arbitration_id=cid),
                               feedback_age_s=self.age, feedback_sequence=self.seq)

    def clear_error(self):
        self.clears += 1
        self.flags = 0


def arm():
    motors = {'running': Drive(1, 2, 0), 'fault': Drive(2, 0, 16),
              'stale': Drive(3, 0, 2, .3), 'powered': Drive(4, 2, 2), 'idle': Drive(7, 0, 0)}
    return SimpleNamespace(motors=motors, _motor_can_ids={k:(m.mid, 0xfd) for k,m in motors.items()})


@pytest.mark.parametrize('side', ['both', 'left', 'right'])
def test_live_native_owner_resets_only_fresh_stopped_faults(side):
    pair = SimpleNamespace(left_arm=arm(), right_arm=arm())
    server = TeleopReset('\0test-' + uuid.uuid4().hex)
    assert request_reset(side, server.address) is None
    server.open()
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            reply = pool.submit(request_reset, side, server.address)
            until = time.monotonic()+1
            while not server.pending and time.monotonic()<until:
                server.poll(pair)
                time.sleep(.001)
            assert server.pending
            server.poll(pair)
            assert server.pending  # old sequence cannot confirm a clear
            for name in ('left','right'):
                for key,m in getattr(pair,name+'_arm').motors.items():
                    assert m.clears == int(key=='fault' and side in ('both',name))
                    m.seq += 1
            server.poll(pair)
            assert 'remain stopped' in reply.result()
            assert not server.pending
    finally:
        server.close()
    assert request_reset(side, server.address) is None
