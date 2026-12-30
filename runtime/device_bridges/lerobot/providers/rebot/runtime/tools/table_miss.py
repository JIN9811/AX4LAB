"""Withdraw an empty jaw only for the recording that opted into table recovery."""
import json
from urllib.parse import urlencode
from urllib.request import urlopen

from mtc_continuation import resolve_execution, task_api_url
from rebot_vr_mock.grasp_geometry import fk
from rebot_vr_mock.gripper_assets import payload_attachments


def recovery_enabled(job):
    try:
        resolve_execution(job)
        if not job.get('run_id'):
            return False
        query = urlencode(dict(run_id=job['run_id'], recovery='table'))
        with urlopen(task_api_url() + '/api/skills/handoff?' + query, timeout=.5) as response:
            return json.load(response).get('enabled') is True
    except (OSError, ValueError, AttributeError):
        return False


def return_empty_gripper(node, job, lease, measured, expected):
    # Distinguish a fully closed jaw (including pad contact) from an
    # undersized or uncertain grasp. Never carry an uncertain payload HOME.
    if not (0 <= measured <= .012 and expected >= .040):
        return False
    if (node.moving or node.scene_has_payload or node.point_release_pending
            or node.stop_event.is_set() or not recovery_enabled(job)):
        return False
    node.pick_check()
    start = node.place_state()
    if payload_attachments(start):
        return False
    j = start.joint_state
    target = fk(node.model, dict(zip(j.name, j.position)))[node.side + '_tcp'].copy()
    target[2, 3] += .055
    node.log('TABLE_MISS_WITHDRAW', side=node.side, run_id=job['run_id'],
             measured_mm=1000 * measured, expected_mm=1000 * expected)
    segment = node.pick_cartesian(start, target, scaling=(.12, .12), max_step=.003)
    segment.joint_trajectory.header.frame_id = 'object-scan:' + node.route_lease_token
    node.pick_run_trajectory(segment, check=node.pick_check, settle=True)
    lease.close()
    node.go_home('home_' + node.side)
    return True
