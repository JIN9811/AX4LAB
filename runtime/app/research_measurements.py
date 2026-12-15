"""Resolve read-only measurement offers from the installed bridge and selected graph."""
from dataclasses import dataclass
from typing import Callable

from device_bridges.serial_communication.catalog import ModuleCatalog
from experiments.disconnected_lab.contracts import PREREQUISITES
from experiments.disconnected_lab.provenance import UTM_PROGRAM
from utils.equipment_profiles import EquipmentProfileRegistry, build_execution_contract


def balance_binding(_controller, mode):
    descriptor = ModuleCatalog().get("cas_mwii_plus").descriptor
    if ("read" not in descriptor["capabilities"] or not any(x["key"] == "weight" for x in descriptor["channels"])
            or "cas.mass" not in PREREQUISITES):
        raise ValueError("The installed balance does not provide the reviewed mass operation")
    return {"binding": descriptor["id"], "version": descriptor["version"], "operation": "cas.mass",
            "provider": "serial_communication", "parser": descriptor["defaults"]["variant"],
            "units": ["kg"], "quantity": "stable_tare_corrected_mass", "mode": mode,
            "result_contract": {"source": "synthetic_cas", "required": ["run_id", "cycle", "specimen_id", "net_kg"],
                                "positive_mass": True}}


def compression_binding(controller, mode):
    from experiments.device_selection import selection
    if selection(controller._deps.paths.memory_root).get("utm", True) is None:
        raise ValueError("No UTM assigned to experiments")
    registry = EquipmentProfileRegistry.default(memory_root=controller._deps.paths.memory_root)
    contract = build_execution_contract(registry.get(registry.selected_id), runtime_mode=mode)
    if (contract.program_id != UTM_PROGRAM or "csv" not in contract.required_evidence
            or "equipment.pyautogui.run" not in controller._deps.agent_context.tools.list_tools()
            or "qm100te.compression" not in PREREQUISITES):
        raise ValueError("The selected equipment profile cannot provide the reviewed compression curve")
    return {"binding": contract.profile_id, "program": contract.program_id, "operation": "qm100te.compression",
            "provider": contract.provider, "units": ["N", "mm"], "quantity": "force_displacement",
            "mode": mode, "contract": contract.to_safe_dict(),
            "result_contract": {"required": ["raw_sha256", "specimen_id", "approved_digest"],
                                "coverage": "full_reviewed_window", "extrapolate": False}}


# Producers describe acquisition. Analysis independently owns metric-to-evidence dependencies.
@dataclass(frozen=True)
class EvidenceProducer:
    reporting_owner: str
    resolve: Callable


PRODUCERS = {"specimen_mass": EvidenceProducer("equipment_agent", balance_binding),
             "compression_curve": EvidenceProducer("equipment_agent", compression_binding)}
