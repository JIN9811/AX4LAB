import json
import time

from test_no_bulk_release import node


def test_status_distinguishes_last_reference_transport_and_measurement(node):
    node.start_motors()
    node.tick()
    side = "right"
    session = node.sessions[side]
    node.lease.values = {side: (0.0, 1.1, 0.0, 0.0, 0.0, 0.0, 0.0)}
    node.lease.reference_time = time.monotonic()
    session.target[1] = 0.9
    session.sent_control[1] = (0.8, 0.0, 1.0, 1.0, 0.0)
    session.sent_control[5] = None  # partial batch
    node.raw[side][1] = 0.7
    reports = []
    node.exit_requested = True
    node.write_status = lambda payload: reports.append(json.loads(payload))
    node.report()
    status = reports[-1]
    assert status["last_accepted_reference_rad"][side][1] == 1.1
    assert status["last_submitted_arm_rad"][side][1] == 0.8
    assert status["last_submitted_arm_rad"][side][5] is None
    assert status["raw"][side][1] == 0.7
    node.lease.reference_time = float("-inf")
    node.report()
    assert reports[-1]["last_accepted_reference_rad"] == {}
