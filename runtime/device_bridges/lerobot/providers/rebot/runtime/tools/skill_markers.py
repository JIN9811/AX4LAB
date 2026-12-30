"""Best-effort phase timestamps for a passive recorder. No robot commands."""
import json
import socket
import time

from rebot_vr_mock.skill_camera import BUS


def mark(node, phase, joined=None, paths=None, *, placement=None, support=None):
    try:
        if not (BUS / 'capture').exists():
            return
        report = getattr(node, 'mtc_transfer', None) or {}
        item = dict(phase=phase.lower(), time=time.monotonic(), arm=node.side,
                    run_id=report.get('run_id'), node_id=report.get('node_id'),
                    source=report.get('source'), destination=report.get('destination'),
                    folder=getattr(getattr(node, 'run_dir', None), 'name', None))
        if placement is not None:
            item['specimen'] = placement[support]['object_settled'].tolist()
        if item['phase'] in ('pregrasp', 'close') and getattr(node, 'specimen_world', None) is not None:
            item['specimen'] = node.specimen_world.tolist()
            if getattr(node, 'pick_object', None) and node.pick_object.primitives:
                item['dimensions'] = list(node.pick_object.primitives[0].dimensions)
        if joined and paths:
            # Keep intermediate joint goals so the exporter can find the
            # actual passage time in accepted commands, even through blends.
            item['joined'] = []
            for name in joined['targets']:
                path = paths[name].joint_trajectory
                item['joined'].append([name, dict(zip(path.joint_names, path.points[-1].positions))])
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
            sock.setblocking(False)
            sock.sendto(json.dumps(item).encode(), str(BUS / 'markers'))
    except Exception:
        # A dropped label can be edited later, never block execution.
        pass
