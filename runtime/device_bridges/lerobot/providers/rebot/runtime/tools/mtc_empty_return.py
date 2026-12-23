"""Publish an empty HOME receipt only after a completed, checked return."""
import math


def record_empty_home(node, job, side, opened):
    # The caller has already executed the existing path. A refused or
    # unverified result with no proof must not grant the next BT alternative.
    if (side not in ('left', 'right') or job.get('assigned_side') != side
            or job.get('held') is not False or not job.get('job_id')
            or node.stop_event.is_set() or node.moving or node.recovery_required):
        return
    node.assert_scan_empty()
    status, joints = node.state(True)
    if (all(abs(joints[f'{side}_joint{i}']) <= math.radians(3) for i in range(1, 7))
            and abs(status['raw'][side][6] - opened) <= math.radians(5)
            and not node.stop_event.is_set() and not node.moving and not node.recovery_required):
        job['empty_home'] = dict(job_id=job['job_id'], side=side)


def require_empty_return(node, side):
    """Validate owner and load after an observation failure, independent of the exception type."""
    if (side not in ('left','right') or side != node.side or node.stop_event.is_set()
            or node.moving or getattr(node,'recovery_required',False)
            or getattr(node,'point_release_pending',False) or getattr(node,'route_cleanup_token',None)
            or getattr(node,'route_lease_token',None)):
        raise RuntimeError('Stopped, moving or unresolved observation')
    node.assert_scan_empty()
    state, _ = node.state(True)
    if (state.get('fault') or state.get('feedback_errors') or side in state.get('released_sides', ())
            or any(state.get('tracking',{}).values()) or node.stop_event.is_set() or node.moving):
        raise RuntimeError('No stationary feedback for empty return')
