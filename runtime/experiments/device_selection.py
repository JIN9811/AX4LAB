"""Experiment preferences share the locked equipment catalogue, not GUI browsing state."""
from pathlib import Path

from utils.equipment_profiles import EquipmentProfileStore

RS = "rebot_b601_rs"
RS_VARIANTS = (RS, "rebot_b601_rs_quest")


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
