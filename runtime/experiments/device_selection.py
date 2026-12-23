"""Experiment preferences share the locked equipment catalogue, not GUI browsing state."""
from pathlib import Path

from utils.equipment_profiles import EquipmentProfileStore

RS = "rebot_b601_rs"
RS_VARIANTS = (RS, "rebot_b601_rs_quest")


def execution_profile(saved: dict, prefs: dict) -> dict:
    """RS uses a bound MTC task, not the standalone LeRobot editor's policy."""
    if prefs.get("robot") != RS:
        return saved
    return dict(profile_id=RS, manipulation_strategy="saved_mtc", policy_type="saved_mtc",
                policy_backend="task_console", policy_path="", policy_repo_id="",
                policy_checkpoint_path="", task_profiles={})


def selection(root: Path) -> dict:
    """Key absent means legacy dispatch. A present null explicitly forbids allocation."""
    data = EquipmentProfileStore(root).read()
    result = {}
    if "experiment_robot" in data:
        result["robot"] = data["experiment_robot"]
    if data.get("experiment_utm_off"):
        result["utm"] = None
    elif data.get("selection_applied"):
        result["utm"] = data["selected_profile_id"]
    return result


def bind_spec(spec: dict, root: Path) -> dict:
    """Pin preferences to the specimen; a changed preference requires another review."""
    current = selection(root)
    if "experiment_devices" in spec and spec["experiment_devices"] != current:
        raise ValueError("Experiment device selection changed. Review the plan again.")
    if not current:
        return spec
    result = dict(spec, experiment_devices=current)
    for role, key in (("robot", "lerobot_profile_id"), ("utm", "equipment_profile_id")):
        if role not in current:
            continue
        requested = spec.get(key)
        if requested and requested != current[role]:
            raise ValueError(f"Requested {role} conflicts with experiment device selection.")
        if current[role] is None:
            result.pop(key, None)
        else:
            result[key] = current[role]
    return result


def role_error(spec: dict, root: Path, role: str, *, clearance=False, executor=None) -> str | None:
    """Check a required stage even for direct, restored or older specs without a pin."""
    current = selection(root)
    if spec.get("experiment_devices", current) != current:
        return "DEVICE_SELECTION_CHANGED"
    if role not in current:
        if role != "robot" or executor not in RS_VARIANTS:
            return None
        selected = RS
    else:
        selected = current[role]
    if not selected:
        return role.upper() + "_NOT_ASSIGNED"
    if role == "utm":
        if spec.get("equipment_profile_id") not in (None, "", selected):
            return "UTM_PROFILE_MISMATCH"
        return None
    if any(spec.get(k) not in (None, "", selected) for k in ("lerobot_profile_id", "robot_profile_id")):
        return "ROBOT_PROFILE_MISMATCH"
    if selected == RS:
        # The installed disposal contract requires verified replay/return evidence.
        # A transfer task is never evidence for a disposal or a replay adapter.
        if clearance:
            return "RS_CLEARANCE_TASK_REQUIRED"
        if not spec.get("mtc_task"):
            return "RS_TRANSFER_TASK_REQUIRED"
    elif (spec.get("mtc_task") is not None or spec.get("robot_task_id") not in
          (None, "", "transfer_to_utm", "clear_utm_to_disposal") or
          (executor is not None and executor != selected)):
        return "ROBOT_PROFILE_MISMATCH"
    return None
