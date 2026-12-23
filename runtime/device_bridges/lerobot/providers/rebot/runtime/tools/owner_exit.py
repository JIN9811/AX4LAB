"""Read-only classification of a planning owner exit shared by the bridge and CLI."""
from pathlib import Path


def idle_exit_pid(snapshot, lifecycle):
    """Match an exited idle owner to a session that was never stopped."""
    pid = snapshot.get("pid")
    if (lifecycle.get("phase") != "ready" or type(pid) is not int or pid <= 1
            or snapshot.get("controller_running") is not False or Path("/proc", str(pid)).exists()
            or snapshot.get("input_source") != "direct" or snapshot.get("enabled") is not True
            or not snapshot.get("manual_enable") or not snapshot.get("planning_support")):
        return None
    if any(snapshot.get(key) for key in (
            "hold_requested", "released_sides", "fault", "feedback_errors", "side_errors",
            "motor_fault_incident", "local_trajectory", "teaching_rearm", "recovery_rearm")):
        return None
    tracking, teaching = snapshot.get("tracking"), snapshot.get("teaching")
    recovery = snapshot.get("recovery")
    if (not isinstance(recovery, dict) or recovery.get("busy") is not False
            or tracking != {"left": False, "right": False}
            or not isinstance(teaching, dict) or set(teaching) != {"left", "right"}
            or any(not isinstance(arm, dict) or arm.get("phase") not in ("IDLE", "HOLD")
                   for arm in teaching.values())):
        return None
    return pid
