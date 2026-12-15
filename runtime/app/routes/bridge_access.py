"""Bridge access: AX4LAB web interface."""

from __future__ import annotations

from fastapi import HTTPException
from device_bridges.windows_pyautogui_bridge import WindowsPyAutoGUIBridge, WindowsPyAutoGUIBridgeConfig
from utils.equipment_profiles import equipment_profile_scope, scoped_equipment_profile_id
from utils.local_pyautogui_bridge import LocalPyAutoGUIBridgeSupervisor


def bind_bridge_access(services):
    def _load_agent_baseline_markdown() -> str:
        """Read baseline markdown for agent program integration."""
        if not services.AGENT_BASELINE_DOC_PATH.exists():
            raise HTTPException(status_code=404, detail=f"Baseline doc not found: {services.AGENT_BASELINE_DOC_PATH}")
        return services.AGENT_BASELINE_DOC_PATH.read_text(encoding="utf-8")

    def _equipment_bridge(profile_id: str = "") -> WindowsPyAutoGUIBridge:
        cfg = services.load_all_configs(services.RUNTIME_PATHS.runtime_root / "configs", paths=services.RUNTIME_PATHS)
        config = WindowsPyAutoGUIBridgeConfig.from_devices_config(cfg.get("devices", {}), repo_root=services.RUNTIME_PATHS.repository_root, paths=services.RUNTIME_PATHS, profile_id=profile_id)
        return WindowsPyAutoGUIBridge(config)

    def _equipment_bridge_for_profile(profile_id: str) -> WindowsPyAutoGUIBridge:
        """Use a stored Skill/job identity even outside the HTTP request's context."""
        viewed = scoped_equipment_profile_id()
        if viewed and viewed != profile_id:
            raise HTTPException(status_code=422, detail="Skill and workspace equipment profiles do not match")
        with equipment_profile_scope(profile_id):
            return services._equipment_bridge()

    def _local_pyautogui_bridge_supervisor() -> LocalPyAutoGUIBridgeSupervisor:

        if services._LOCAL_PYAUTOGUI_BRIDGE_SUPERVISOR is None:
            services._LOCAL_PYAUTOGUI_BRIDGE_SUPERVISOR = LocalPyAutoGUIBridgeSupervisor(services.RUNTIME_PATHS.repository_root, paths=services.RUNTIME_PATHS)
        return services._LOCAL_PYAUTOGUI_BRIDGE_SUPERVISOR

    return (
        _load_agent_baseline_markdown,
        _equipment_bridge,
        _equipment_bridge_for_profile,
        _local_pyautogui_bridge_supervisor,
    )
