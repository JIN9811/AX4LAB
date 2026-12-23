"""Deterministic FEM and UTM fixtures; neither source opens a device transport."""
from copy import deepcopy
import json
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from device_bridges.windows_pyautogui.program_request import program_payload
from experiments.schemas import FEAResult, UTMRecord
from mcp_tools.tool_registry import ToolRegistry
from utils.equipment_profiles import DEFAULT_UTM_PROFILE_ID, EquipmentProfileRegistry, build_execution_contract


def fixture_value(index, source, seed):
    target = (1.1, 1.8, 2.7, 2.35, 1.6)[index]
    error = Random(f"{seed}.{source}.{index}").uniform(-0.04, 0.04)
    return target + error + (0.65 - 0.15 * index if source == "fem" else 0)


def worker_spec():
    from device_bridges.windows_pyautogui.bridge import DEFAULT_REGISTERED_PROGRAMS

    # Resolve only shipped registrations. No paired worker, connection
    # memory, private profile override or credential is read.
    with TemporaryDirectory() as directory:
        profile = EquipmentProfileRegistry.default(memory_root=Path(directory)).get(DEFAULT_UTM_PROFILE_ID)
    contract = build_execution_contract(profile, runtime_mode="test")
    program = DEFAULT_REGISTERED_PROGRAMS.get(contract.program_id)
    if contract.provider != "windows_pyautogui" or not program or not program.get("sequence"):
        raise ValueError("The shipped UTM recording contract is unavailable")
    return {
        "profile": profile.profile_id,
        "contract": contract.to_safe_dict(),
        "program": deepcopy(program),
        "settings": {**contract.bridge_payload, "program_id": contract.program_id, "export_glob": "*.csv",
                     "require_screen_assertions": True,
                     "locators": {name: {"image_path": name + ".png"} for name in profile.required_locators}},
    }


def design(plan, index):
    width = plan["setup"]["widths_mm"][index]
    return {"specimen_id": f"straight-{width:g}mm", "spoke_thickness_mm": width,
            "geometry": "airless_straight", "material": plan["setup"]["material"],
            "loadcase": plan["setup"]["loadcase"]}


def observe_fem(plan, index):
    sample = design(plan, index)
    request = {"design": sample, "requested_metric": "compressive_strength_mpa", "unit": "MPa"}
    registry = ToolRegistry()

    def synthetic_solver(payload):
        if payload != request:
            raise ValueError("The FEM request changed after review")
        return FEAResult(sim_id=sample["specimen_id"] + "-fem", specimen_id=sample["specimen_id"],
                         material_params={"material": sample["material"]}, loadcase=sample["loadcase"],
                         metrics={"compressive_strength_mpa": fixture_value(index, "fem", plan["seed"])},
                         uncertainty={"sd_mpa": 0.12}, solver_meta={"kind": "synthetic"},
                         provenance={"source": "synthetic_fem", "request": payload}).model_dump()

    registry.register("cae.run_static_analysis", synthetic_solver)
    return registry.call("cae.run_static_analysis", request)


def observe_utm(plan, index):
    sample = design(plan, index)
    worker = plan["setup"]["worker"]
    settings = worker["settings"]
    contract = worker["contract"]
    if contract["runtime_mode"] != "test" or contract["program_id"] != settings["program_id"]:
        raise ValueError("The UTM rehearsal must match the reviewed test-mode contract")
    request = SimpleNamespace(**settings, command="", artifact_timeout_s=None, stable_for_sec=None,
                              expected_export_path="", target_window="", target_window_regex="",
                              require_window_focus=False, manual_save_required_if_no_artifact=True,
                              sequence=worker["program"]["sequence"])
    packet = program_payload(request, plan["run_id"], sample["specimen_id"], recording_only=True)
    packet["sequence_id"] = plan["operation_id"]
    serialized = json.dumps(packet, sort_keys=True, ensure_ascii=False, allow_nan=False)
    observation_id = f"{plan['run_id']}-{sample['specimen_id']}-synthetic-utm"
    capture = {"serialized": serialized, "transmitted": False, "stage": "utm",
               "execution_id": observation_id, "preflight": "recording_contract_only"}
    value = UTMRecord(test_id=observation_id, specimen_id=sample["specimen_id"],
                      material_batch=sample["material"], eng_stress_mpa=[fixture_value(index, "utm", plan["seed"])],
                      uncertainty={"sd_mpa": 0.05}, provenance={"source": "synthetic_utm", "design": sample})
    return value.model_dump(), capture
