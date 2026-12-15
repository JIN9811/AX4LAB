"""Passive device evidence for conversation. A link never grants execution readiness."""
from functools import lru_cache
import re

from agents.core.orchestrator.capabilities import OwnerCatalog
from app.research_measurements import PRODUCERS, balance_binding
from device_bridges.module_discovery import discover_bridge_modules
from device_bridges.printer_fleet.monitoring import cached_planning_connections
from orchestrator.approval_binding import fingerprint


_ID = re.compile(r"[a-zA-Z][a-zA-Z0-9_.-]{0,95}")


@lru_cache(maxsize=1)
def _installed():
    # Module descriptors are code-owned and contain no live connection state.
    return tuple(sorted(m.module_id for m in discover_bridge_modules()))


def _stage_for(context, owner, enabled):
    if owner not in enabled:
        return None
    stages = {stage for graph in context["graphs"] for stage, row in graph["stages"].items()
              if row.get("owner") == owner}
    return next(iter(stages)) if len(stages) == 1 else None


def _live(controller, context):
    serial = controller._deps.agent_context.tools.resource("serial.existing_owner")
    service = serial() if callable(serial) else None
    serial_rows = service.cached_planning_connections() if service is not None else []
    enabled = controller._deps.agent_registry.active_names()
    try:
        balance = balance_binding(controller, "live") if serial_rows else {}
    except (ValueError, OSError):
        # Other serial modules can still expose channels without a registered mass protocol.
        balance = {}
    rows = []
    for item in serial_rows:
        stage = None
        if item["device"] == balance.get("binding") and "weight" in item["channels"]:
            stage = _stage_for(context, PRODUCERS["specimen_mass"].reporting_owner, enabled)
        # An observed raw channel does not prove a tare, stable specimen mass or a validated experiment.
        rows.append({"bridge": "serial_communication", "device": item["device"], "stage": stage,
                     "ref": fingerprint(["serial_communication", item["binding"], item["revision"]]),
                     "connection": "connected", "basis": "fresh_decoded_serial_channel",
                     "channels": item["channels"], "capabilities": item["capabilities"]})
    for item in cached_planning_connections():
        # A telemetry subscription is not bound to the selected fabrication profile or its print command.
        rows.append({"bridge": "printer_fleet", "device": item["device"], "stage": None,
                     "ref": fingerprint(["printer_fleet", item["binding"]]),
                     "connection": "connected", "basis": "fresh_mqtt_subscription",
                     "channels": item["channels"], "capabilities": []})
    return rows


def _recorded(controller, context):
    state = controller._state
    specimen = (state.current_experiment_spec or {}).get("specimen_id")
    enabled = controller._deps.agent_registry.active_names()
    rows = []
    for owner, entries in context["owner_reports"].items():
        stage = _stage_for(context, owner, enabled)
        if not stage:
            continue
        records = state.run_metadata.get("availability_reports", {}).get(owner, {})
        for operation, view in entries.items():
            if (not _ID.fullmatch(operation) or view.get("status") != "ready"
                    or view.get("source") != "recording_only"):
                continue
            raw = records.get(operation, {})
            current = OwnerCatalog._availability(owner, operation, state, raw)
            if (current.get("status") != "ready" or current.get("source") != "recording_only"
                    or raw.get("mode") != "test" or raw.get("run_id") != state.run_id
                    or type(raw.get("cycle")) is not int or raw["cycle"] != state.loop_count
                    or "specimen_id" not in raw or raw["specimen_id"] != specimen
                    or raw.get("owner") != owner or raw.get("capability") != operation):
                continue
            rows.append({"bridge": "owner_report", "device": owner, "stage": stage, "capabilities": [operation],
                         "ref": fingerprint([owner, operation, raw.get("binding"), state.run_id, state.loop_count, specimen]),
                         "connection": "simulated", "basis": "scoped_recording_only", "channels": []})
    return rows


def skill_references(controller, *, installed_only=False):
    from app.equipment_skill_selection import planning_skills
    from agents.equipment.agent import LabEquipmentAgent
    from utils.equipment_profiles import EquipmentProfileRegistry
    from utils.equipment_skill_runtime import EquipmentSkillRegistry

    ctx = controller._deps.agent_context
    paths = getattr(ctx, "paths", None)
    if paths is None or (not installed_only and "equipment_agent" not in controller._deps.agent_registry.active_names()):
        return {"authority": "selection_only", "complete": False, "profiles": {}, "skills": []}
    profiles = EquipmentProfileRegistry.default(memory_root=paths.memory_root)
    registry = EquipmentSkillRegistry(LabEquipmentAgent._skill_registry_root(ctx))
    catalog = planning_skills(registry, profiles)
    from experiments.device_selection import selection
    prefs = selection(paths.memory_root)
    if "utm" in prefs:
        catalog["profiles"] = {k: v for k, v in catalog["profiles"].items() if k == prefs["utm"]}
        catalog["skills"] = [s for s in catalog["skills"] if s["target_profile"] == prefs["utm"]]
    if installed_only:
        # Package identity cannot depend on the previous graph or the current run mode.
        return catalog
    if profiles.selected_id in catalog["profiles"]:
        from app.research_measurements import compression_binding
        try:
            offer = compression_binding(controller, controller._state.mode.value)
        except ValueError:
            offer = None
        if offer and offer["binding"] == profiles.selected_id:
            catalog["profiles"][profiles.selected_id]["measurement_contract"] = {
                key: offer[key] for key in ("operation", "quantity", "units")}
    return catalog


def equipment_for_planning(controller, context):
    mode = controller._state.mode.value
    rows = []
    if mode == "live":
        rows = _live(controller, context)
    elif mode == "test":
        rows = _recorded(controller, context)
    observed = {row["bridge"] for row in rows}
    # Unknown includes installed bridges with no existing fresh, attributable observation.
    rows.extend({"bridge": bridge, "device": None, "stage": None, "ref": None, "connection": "unknown",
                 "basis": "no_passive_connection_evidence", "channels": [], "capabilities": []}
                for bridge in _installed() if bridge not in observed)
    if len(rows) > 64:
        raise ValueError("Equipment evidence exceeds the review limit.")
    choices = context.get("experiment_devices")
    from app.device_capabilities import planning_review
    return {"mode": mode, **({"experiment_devices": choices} if choices else {}),
            **planning_review(controller, choices or {}),
            "devices": sorted(rows, key=lambda r: (r["bridge"], r["ref"] or ""))}
