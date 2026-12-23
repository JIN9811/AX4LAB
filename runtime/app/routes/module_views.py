"""Module views: AX4LAB web interface."""

from __future__ import annotations

import re
from pathlib import Path
import yaml
from typing import Any
from graphs import ModuleConfigStore
from utils.yaml_cache import read_yaml


def _agent_manifest_short(agent_id: str, label: str = "") -> str:
    """Return the stable Live GUI short code for one manifest agent."""
    mapping = {
        "objective": "OBJ",
        "orchestrator": "ORC",
        "design": "DSN",
        "specimen": "SPC",
        "vision": "VIS",
        "manipulation": "MAN",
        "equipment": "EQP",
        "analysis": "ANL",
        "knowledge": "KNW",
        "bo": "BO",
        "guardian": "GRD",
    }
    clean = str(agent_id or "").strip().lower()
    if clean in mapping:
        return mapping[clean]
    text = re.sub(r"[^A-Za-z0-9]+", "", str(label or agent_id or "AGT")).upper()
    return (text[:3] or "AGT")


def _agent_manifest_icon_path(agent_id: str) -> str:
    """Return the default Live GUI icon path for one manifest agent."""
    mapping = {
        "objective": "objective.svg",
        "orchestrator": "orchestrator.svg",
        "design": "design_agent.svg",
        "specimen": "specimen_agent.svg",
        "vision": "vision_agent.svg",
        "manipulation": "manipulation_agent.svg",
        "equipment": "equipment_agent.svg",
        "analysis": "analysis_agent.svg",
        "knowledge": "knowledge_agent.svg",
        "bo": "bo_agent.svg",
        "guardian": "guardian_agent.svg",
    }
    filename = mapping.get(str(agent_id or "").strip().lower(), "artifact.svg")
    return f"/static/live_gui_icons/{filename}"


def bind_module_views(services):
    def _module_ui_payload(module_id: str, *, module_root: Path | None = None) -> tuple[dict[str, Any], str]:
        """Read optional module-local ui.yaml descriptor without requiring it to exist."""
        if not module_id or module_id == "objective":
            return {}, ""
        try:
            safe_module = ModuleConfigStore.safe_module_id(module_id)
        except ValueError:
            return {}, ""
        ui_path = (module_root or services.RUNTIME_MODULE_ROOT) / safe_module / "ui.yaml"
        if not ui_path.exists():
            return {}, ""
        try:
            raw = read_yaml(ui_path) or {}
        except (OSError, yaml.YAMLError, ValueError, RecursionError):
            return {}, str(ui_path)
        ui = raw.get("ui", raw) if isinstance(raw, dict) else {}
        return services._normalize_module_ui_descriptor(ui if isinstance(ui, dict) else {}, owner=safe_module), str(ui_path)

    return _module_ui_payload
