"""Experiment devices: AX4LAB web interface."""

from __future__ import annotations

from app.routes.skill_jobs import _EQUIPMENT_SKILL_AUTHORING_THREADS, _EQUIPMENT_SKILL_DEPLOYMENT_THREADS


def bind_experiment_devices(services):
    def _equipment_jobs_busy():
        return bool(services._EQUIPMENT_AGENTIC_ACTIVE_PROFILES or services._EQUIPMENT_CONSOLE_ACTIVE_PROFILES
                    or _EQUIPMENT_SKILL_AUTHORING_THREADS or _EQUIPMENT_SKILL_DEPLOYMENT_THREADS)

    def _experiment_devices_busy():
        with services._EQUIPMENT_AGENTIC_RUN_GUARD:
            if _equipment_jobs_busy():
                return True
        return any(bridge._latest_active_session(workflow)
                   for bridge in (services._lerobot_bridge(), services._registered_lerobot_bridge()) if bridge is not None
                   for workflow in ("teleoperate", "record", "rollout", "replay"))

    def _experiment_press_paired(key):
        status = services._equipment_bridge(profile_id=key).connection_status()
        return any(row.get("candidate_alias") == status.get("selected_candidate") and row.get("token_configured")
                   for row in status.get("candidates", []))

    return (
        _equipment_jobs_busy,
        _experiment_devices_busy,
        _experiment_press_paired,
    )
