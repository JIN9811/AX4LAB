"""Camera access: AX4LAB web interface."""

from __future__ import annotations

from device_bridges.specimen_pose_tracker import SpecimenPoseTrackerBridge, get_specimen_pose_tracker_bridge
from device_bridges.utm_runtime_bridge import UTMRuntimeProcessManager, get_utm_runtime_manager


def bind_camera_access(services):
    def _utm_runtime_bridge() -> UTMRuntimeProcessManager:
        """Return the shared UTM ROS runtime manager used by GUI routes and tools."""

        if services._utm_runtime_manager is None:
            cfg = services.load_all_configs(services.RUNTIME_PATHS.runtime_root / "configs", paths=services.RUNTIME_PATHS)
            services._utm_runtime_manager = get_utm_runtime_manager(cfg.get("devices", {}), repo_root=services.RUNTIME_PATHS.repository_root, paths=services.RUNTIME_PATHS)
        return services._utm_runtime_manager

    def _specimen_pose_tracker_bridge() -> SpecimenPoseTrackerBridge:
        """Return the shared one-shot D455F specimen pose tracker bridge."""

        if services._specimen_pose_tracker is None:
            cfg = services.load_all_configs(services.RUNTIME_PATHS.runtime_root / "configs", paths=services.RUNTIME_PATHS)
            services._specimen_pose_tracker = get_specimen_pose_tracker_bridge(cfg.get("devices", {}), repo_root=services.RUNTIME_PATHS.repository_root, paths=services.RUNTIME_PATHS)
        return services._specimen_pose_tracker

    return (
        _utm_runtime_bridge,
        _specimen_pose_tracker_bridge,
    )
