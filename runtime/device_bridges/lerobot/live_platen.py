"""Read the registered Rebot workcell, without opening a serial port or commanding a pose."""
import json
import math
from pathlib import Path
import time

from experiments.removal import REMOVAL_TASKS
from experiments.transfer_mass import WEIGH


def uses_platen(task):
    return (task.get("target") == "physical" and task.get("mode") == "planning"
            and (task.get("task_id") in REMOVAL_TASKS or task.get("task_id") in WEIGH))


def _finite(v):
    return type(v) in (int, float) and math.isfinite(v)


def _blocked(reason):
    return dict(ready=False, note=reason, failure_code="RS_UTM_SURFACE_UNAVAILABLE")


def check(scene, revision, now):
    """Match the Rebot surface and serial freshness windows, never a retained position."""
    if (type(revision) is not int or not isinstance(scene, dict) or not _finite(scene.get("timestamp"))
            or not 0 <= now - scene["timestamp"] < 5):
        return _blocked("UTM · no current planning scene")
    u = scene.get("utm")
    if (not isinstance(u, dict) or u.get("applied") is not True or u.get("layout_revision") != revision
            or u.get("requested_layout_revision") != revision):
        return _blocked("UTM · scene revision pending")
    if (u.get("mode") != "serial" or u.get("gap_source") != "serial" or u.get("serial_connected") is not True
            or not _finite(u.get("serial_received_at")) or not 0 <= now - u["serial_received_at"] <= 2):
        return _blocked("QM100T · no live serial position")
    gap = u.get("gap_mm")
    contacts = u.get("contacts")
    if (not _finite(gap) or not 0 < gap <= 740 or gap != u.get("requested_gap_mm")
            or not isinstance(contacts, dict) or not all(
                isinstance(contacts.get(k), list) and len(contacts[k]) == 3 and all(map(_finite, contacts[k]))
                for k in ("lower", "upper"))):
        return _blocked("UTM · platen geometry pending")
    clearance = contacts["upper"][2] - contacts["lower"][2]
    if clearance <= .006 or not math.isclose(1000 * clearance, gap, abs_tol=1e-6):
        return _blocked("UTM · inconsistent platen geometry")
    return dict(ready=True, note=f"QM100T · live {gap:g} mm", gap_mm=gap)


def observe(provider):
    try:
        base = Path(provider.paths.runtime_root) / ".runtime" / "workcell-scene"
        moveit = json.loads((base / "moveit-status.json").read_bytes())
        scene = json.loads((base / "live.json").read_bytes())
        now = time.time()
        if (moveit["state"] == "connected" and moveit["source_revision"] == moveit["revision"]
                and _finite(moveit["timestamp"]) and 0 <= now - moveit["timestamp"] < 5):
            return check(scene, moveit["revision"], now)
    except (OSError, ValueError, KeyError, TypeError, OverflowError, AttributeError):
        pass
    return _blocked("UTM · MoveIt scene unavailable")


def services(provider):
    result = provider.service_status()
    return {**result, "services": {**result["services"], "platen": observe(provider)}}
