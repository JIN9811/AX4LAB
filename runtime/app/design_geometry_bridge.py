"""Planning adaptation for catalog geometry; never rebuild verified geometry."""
from copy import deepcopy

from orchestrator.state import Mode
from workspaces.design.agent_inputs import canonical_geometry


def planning_spec(controller, base, constraints):
    request = base["geometry_request"]
    locked = {"geometry_request": request, "geometry_type": request["geometry_id"],
              "specimen_size_mm": request["specimen_size_mm"], "orientation_deg": request["orientation_deg"],
              "material": base.get("material"), "representation": request["representation"]}
    locked.update(request["parameters"])
    for key, expected in locked.items():
        if key not in constraints:
            continue
        actual = constraints[key]
        if key == "geometry_type":
            actual = canonical_geometry(actual)
        if key == "orientation_deg" and type(actual) in (int, float):
            actual = [0, 0, actual]
        if actual != expected:
            raise ValueError("Cannot change generated/locked geometry input: " + key)
    if "geometry_parameters" in constraints:
        for key, value in constraints["geometry_parameters"].items():
            if request["parameters"].get(key) != value:
                raise ValueError("Cannot change generated/locked geometry parameter: " + key)
    result = deepcopy(base)
    from app import planning_printer
    defaults = planning_printer.defaults(controller, constraints)
    test_handoff = bool(constraints.get("test_mode_autofill") or constraints.get("test_mode_llm_generated"))
    print_options = constraints.get("print", {})
    if not isinstance(print_options, dict):
        raise ValueError("print options must be an object")
    start = bool(print_options.get("start_immediately", constraints.get("start_immediately_live",
                                                                              defaults.get("start_immediately_live", True))))
    live_print = controller._state.mode == Mode.LIVE and not test_handoff and start
    calibration = controller._print_start_calibration_flags(defaults)
    result["print"] = {"storage": defaults["storage"], "overwrite": True,
        "bed_leveling": calibration["bed_leveling"], "flow_cali": calibration["flow_cali"],
        **deepcopy(print_options), "start_immediately": live_print, "physical_intent": live_print,
        "confirm_physical_print": live_print}
    ejection = constraints.get("ejection", {})
    if not isinstance(ejection, dict):
        raise ValueError("ejection options must be an object")
    result["ejection"] = {**deepcopy(ejection), "enabled": bool(ejection.get("enabled",
        ejection.get("allow_ejection", live_print or defaults.get("allow_ejection", False))))}
    # Execution settings stay on the existing path; no generated family fields,
    # evidence, mass estimates, IDs or fingerprints are adapted here.
    for key in ("printer_selection", "printer_profile_id", "specimen_placement", "printer_profile", "slicer_profile_hint", "storage",
                "first_layer_height_mm", "slow_first_layer_enabled", "first_layer_speed_mm_s",
                "bed_temperature_c", "first_layer_bed_temperature_c", "skirt_enabled"):
        if key in constraints:
            result[key] = deepcopy(constraints[key])
        elif key not in result and key in defaults:
            result[key] = deepcopy(defaults[key])
    for key in ("test_mode_autofill", "test_mode_llm_generated", "printer_test_path", "test_printer_path",
                "printer_bridge_mode", "printer_test_mode", "test_printer_transport", "allow_test_printer_live",
                "allow_test_equipment_live", "equipment_agentic_confirm_execute", "equipment_profile_id",
                "test_mode_profile", "test_total_cycles"):
        if key in constraints:
            result[key] = deepcopy(constraints[key])
    policy = controller._normalize_execution_policy(constraints.get("execution_policy", base.get("execution_policy")))
    if policy:
        result["execution_policy"] = policy
    selected = controller._specimen_printer_path(result)
    if test_handoff and selected and isinstance(result.get("test_mode_profile"), dict):
        result = controller._apply_specimen_printer_choice_to_spec(result, selected)
    return result
