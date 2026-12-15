"""Bridge descriptors: AX4LAB web interface."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any
from fastapi import HTTPException
from graphs import GraphConfig
from app.runtime_requests import PRIMARY_RUNTIME_GRAPH_ID
from app.runtime_requests import RuntimeBridgeActionSaveRequest


def _bridge_workspace_path(workspace: str, bridge_id: str = "") -> str:
    """Normalize legacy workspace aliases to the current GUI routes."""
    clean = str(workspace or "").strip()
    aliases = {
        "/windows-equipment": "/equipment/windows",
    }
    if clean in aliases:
        return aliases[clean]
    if clean:
        return clean
    defaults = {
        "windows_pyautogui_bridge": "/equipment/windows",
        "lerobot_bridge": "/lerobot",
        "camera_utm_bridge": "/lerobot",
        "printer_fleet": "/printer",
    }
    return defaults.get(str(bridge_id or "").strip(), "")


def _bridge_endpoint_defaults(bridge_id: str, workspace: str) -> tuple[str, str]:
    """Return read-only health and preflight endpoints for one known bridge."""
    mapping = {
        "printer_fleet": ("/api/printer/status", "/api/printer/spc-readiness"),
        "lerobot_bridge": ("/api/lerobot/config", "/api/lerobot/profiles/validate"),
        "windows_pyautogui_bridge": ("/api/equipment/windows/readiness", "/api/equipment/windows/live-preflight"),
        "camera_utm_bridge": ("/api/lerobot/config", "/api/lerobot/camera/test"),
    }
    return mapping.get(str(bridge_id or "").strip(), ("/api/devices/state", workspace or "/api/devices/state"))


def _bridge_evidence_defaults(bridge_id: str, tools: list[str]) -> list[str]:
    """Return default evidence contracts for graph-declared bridges."""
    mapping = {
        "printer_fleet": ["printer_prepare.v1", "printer_runtime.v1", "slicer_artifact.v1"],
        "lerobot_bridge": ["robot_task_result.v1", "lerobot_session.v1", "camera_capture.v1"],
        "windows_pyautogui_bridge": ["equipment_result.v1", "utm_data_ready.v1", "screen_evidence.v1"],
        "camera_utm_bridge": ["camera_capture.v1", "vision_signal.v1", "utm_result.v1"],
    }
    defaults = list(mapping.get(str(bridge_id or "").strip(), []))
    for tool in tools:
        clean = str(tool or "").strip()
        if not clean:
            continue
        contract = f"tool:{clean}"
        if contract not in defaults:
            defaults.append(contract)
    return defaults


def _normalize_bridge_action(
    action: dict[str, Any],
    *,
    workspace: str,
    source: str = "graph.metadata.device_bridges.actions",
) -> dict[str, object]:
    """Normalize graph-supplied bridge action metadata for GUI consumers."""
    action_id = str(action.get("id") or action.get("action") or "").strip() or "action"
    endpoint = str(action.get("endpoint") or action.get("url") or workspace or "").strip()
    method = str(action.get("method") or "GET").strip().upper() or "GET"
    kind = str(action.get("kind") or ("navigation" if endpoint and not endpoint.startswith("/api/") else "api")).strip()
    read_only = bool(action.get("read_only", method == "GET" and not bool(action.get("requires_confirmation"))))
    requires_confirmation = bool(action.get("requires_confirmation", False))
    live_card_runnable = (
        action_id == "open_workspace"
        or (read_only and method == "GET" and endpoint.startswith("/api/"))
    )
    handoff_required = not live_card_runnable
    return {
        "id": action_id,
        "label": str(action.get("label") or action_id.replace("_", " ").title()),
        "kind": kind,
        "method": method,
        "endpoint": endpoint,
        "requires_confirmation": requires_confirmation,
        "read_only": read_only,
        "tool": str(action.get("tool") or ""),
        "mode_support": action.get("mode_support", ["test", "live"]) if isinstance(action.get("mode_support", ["test", "live"]), list) else ["test", "live"],
        "source": source,
        "live_card_runnable": live_card_runnable,
        "handoff_required": handoff_required,
        "handoff_workspace": workspace if handoff_required else "",
        "blocked_reason": "workspace_handoff_required" if handoff_required else "",
    }


def _clean_bridge_action_descriptor(action: dict[str, Any], *, workspace: str) -> dict[str, Any]:
    """Validate and normalize an editable bridge action descriptor for graph metadata."""
    action_id = re.sub(r"[^a-zA-Z0-9_.:-]+", "_", str(action.get("id") or action.get("action") or "").strip())[:80]
    if not action_id:
        raise HTTPException(status_code=400, detail="Bridge action id is required.")
    label = str(action.get("label") or action_id.replace("_", " ").title()).strip()[:120]
    method = str(action.get("method") or "GET").strip().upper()
    if method not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
        raise HTTPException(status_code=400, detail=f"Unsupported bridge action method={method}")
    endpoint = str(action.get("endpoint") or action.get("url") or "").strip()
    if not endpoint:
        endpoint = workspace
    if not endpoint.startswith("/"):
        raise HTTPException(status_code=400, detail="Bridge action endpoint must be a local absolute path.")
    kind = str(action.get("kind") or ("api" if endpoint.startswith("/api/") else "navigation")).strip().lower()
    if kind not in {"api", "navigation", "workspace"}:
        raise HTTPException(status_code=400, detail=f"Unsupported bridge action kind={kind}")
    if kind == "api" and not endpoint.startswith("/api/"):
        raise HTTPException(status_code=400, detail="API bridge actions must target an /api/ endpoint.")
    if kind in {"navigation", "workspace"} and method != "GET":
        raise HTTPException(status_code=400, detail="Navigation bridge actions must use GET.")
    requires_confirmation = bool(action.get("requires_confirmation", method != "GET"))
    read_only = bool(action.get("read_only", method == "GET" and not requires_confirmation))
    mode_support = action.get("mode_support", ["test", "live"])
    if not isinstance(mode_support, list):
        mode_support = ["test", "live"]
    clean_modes = []
    for mode in mode_support:
        clean_mode = str(mode or "").strip()
        if clean_mode and clean_mode not in clean_modes:
            clean_modes.append(clean_mode)
    if not clean_modes:
        clean_modes = ["test", "live"]
    descriptor: dict[str, Any] = {
        "id": action_id,
        "label": label or action_id,
        "kind": kind,
        "method": method,
        "endpoint": endpoint,
        "requires_confirmation": requires_confirmation,
        "read_only": read_only,
        "mode_support": clean_modes,
    }
    tool = str(action.get("tool") or "").strip()
    if tool:
        descriptor["tool"] = tool
    return descriptor


def _bridge_action_defaults(bridge_id: str, *, workspace: str, health_endpoint: str, preflight_endpoint: str) -> list[dict[str, object]]:
    """Return a standard action set when graph metadata does not declare one."""
    return [
        _normalize_bridge_action(
            {
                "id": "open_workspace",
                "label": "Open Workspace",
                "kind": "navigation",
                "method": "GET",
                "endpoint": workspace,
                "read_only": True,
            },
            workspace=workspace,
            source="backend.standard_bridge_action",
        ),
        _normalize_bridge_action(
            {
                "id": "health_check",
                "label": "Health Check",
                "kind": "api",
                "method": "GET",
                "endpoint": health_endpoint,
                "read_only": True,
            },
            workspace=workspace,
            source="backend.standard_bridge_action",
        ),
        _normalize_bridge_action(
            {
                "id": "preflight",
                "label": "Preflight",
                "kind": "api",
                "method": "POST" if preflight_endpoint.startswith("/api/") and bridge_id in {"lerobot_bridge", "windows_pyautogui_bridge", "camera_utm_bridge"} else "GET",
                "endpoint": preflight_endpoint,
                "read_only": bridge_id not in {"lerobot_bridge", "windows_pyautogui_bridge", "camera_utm_bridge"},
            },
            workspace=workspace,
            source="backend.standard_bridge_action",
        ),
    ]


def _normalized_bridge_manifests(metadata: dict[str, Any], health: dict[str, Any] | None = None) -> list[dict[str, object]]:
    """Normalize graph bridge metadata into the shared GUI/IDE registry shape."""
    bridges = metadata.get("device_bridges") if isinstance(metadata.get("device_bridges"), list) else []
    health = health if isinstance(health, dict) else {}
    from device_bridges.module_discovery import discover_bridge_modules
    installed = {
        runtime_id: module.describe()
        for module in discover_bridge_modules()
        for runtime_id in module.describe().get("runtime_bridge_ids", [])
    }
    normalized: list[dict[str, object]] = []
    for index, item in enumerate(bridges):
        bridge = item if isinstance(item, dict) else {}
        bridge_id = str(bridge.get("id") or f"bridge_{index + 1}").strip()
        if not bridge_id:
            continue
        descriptor = installed.get(bridge_id, {})
        label = str(bridge.get("label") or bridge_id)
        if label in descriptor.get("legacy_labels", []) or label == bridge_id:
            label = descriptor.get("label", label)
        workspace = _bridge_workspace_path(str(bridge.get("workspace") or ""), bridge_id)
        tools = bridge.get("tools", []) if isinstance(bridge.get("tools"), list) else []
        health_default, preflight_default = _bridge_endpoint_defaults(bridge_id, workspace)
        health_endpoint = str(bridge.get("health_endpoint") or health_default)
        preflight_endpoint = str(bridge.get("preflight_endpoint") or preflight_default)
        raw_actions = bridge.get("actions", []) if isinstance(bridge.get("actions"), list) else []
        actions = [
            _normalize_bridge_action(action, workspace=workspace, source="graph.metadata.device_bridges.actions")
            for action in raw_actions
            if isinstance(action, dict)
        ]
        if not actions:
            actions = _bridge_action_defaults(
                bridge_id,
                workspace=workspace,
                health_endpoint=health_endpoint,
                preflight_endpoint=preflight_endpoint,
            )
        evidence_contracts = bridge.get("evidence_contracts", []) if isinstance(bridge.get("evidence_contracts"), list) else []
        if not evidence_contracts:
            evidence_contracts = _bridge_evidence_defaults(bridge_id, [str(tool) for tool in tools])
        normalized.append(
            {
                "id": bridge_id,
                "label": label,
                "module_ui": descriptor.get("ui", {}),
                "workspace": workspace,
                "tools": tools,
                "config": str(bridge.get("config") or ""),
                "live_boundary": str(bridge.get("live_boundary") or ""),
                "health_endpoint": health_endpoint,
                "preflight_endpoint": preflight_endpoint,
                "actions": actions,
                "custom_action_count": len(raw_actions),
                "live_card_runnable_action_count": sum(1 for action in actions if action.get("live_card_runnable")),
                "evidence_contracts": evidence_contracts,
                "health": health.get(bridge_id, {}) if isinstance(health, dict) else {},
                "source": "graph.metadata.device_bridges",
                "order": index,
            }
        )
    return normalized


def _graph_config_digest(config: GraphConfig) -> str:
    """Return a stable digest for dry-run gating against the active graph payload."""
    payload = json.dumps(config.model_dump(mode="json"), ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def bind_bridge_descriptors(services):
    def _save_runtime_bridge_action_descriptor(bridge_id: str, req: RuntimeBridgeActionSaveRequest) -> dict[str, object]:
        """Persist one editable bridge action descriptor into active graph metadata."""
        if services.controller.snapshot().get("is_running"):
            raise HTTPException(status_code=409, detail="Cannot modify bridge descriptors while a run is active.")
        graph_id = str(req.graph_id or PRIMARY_RUNTIME_GRAPH_ID).strip() or PRIMARY_RUNTIME_GRAPH_ID
        config = services._load_runtime_graph_config(graph_id)
        payload = config.model_dump(mode="json")
        metadata = payload.setdefault("metadata", {})
        if not isinstance(metadata, dict):
            metadata = {}
            payload["metadata"] = metadata
        bridges = metadata.get("device_bridges")
        if not isinstance(bridges, list):
            bridges = []
            metadata["device_bridges"] = bridges

        clean_bridge_id = str(bridge_id or "").strip()
        target_bridge: dict[str, Any] | None = None
        for item in bridges:
            if isinstance(item, dict) and str(item.get("id") or "").strip() == clean_bridge_id:
                target_bridge = item
                break
        if target_bridge is None:
            raise HTTPException(status_code=404, detail=f"Unknown bridge_id={bridge_id}")

        workspace = _bridge_workspace_path(str(target_bridge.get("workspace") or ""), clean_bridge_id)
        descriptor = _clean_bridge_action_descriptor(dict(req.action), workspace=workspace)
        actions = target_bridge.get("actions")
        if not isinstance(actions, list):
            actions = []
            target_bridge["actions"] = actions
        replaced = False
        for index, item in enumerate(actions):
            if isinstance(item, dict) and str(item.get("id") or item.get("action") or "").strip() == descriptor["id"]:
                actions[index] = descriptor
                replaced = True
                break
        if not replaced:
            actions.append(descriptor)

        try:
            updated_config = GraphConfig.model_validate(payload)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid graph metadata after bridge action save: {exc}") from exc

        compiler = services._runtime_graph_compiler(updated_config)
        errors = compiler.validate()
        if errors:
            raise HTTPException(status_code=400, detail={"message": "Graph validation failed after bridge action save.", "errors": errors})

        version = services._graph_version_store(graph_id).save_version(
            graph_id,
            updated_config.model_dump(mode="json"),
            reason=req.reason or "runtime_bridge_action_save",
            author=req.author or "operator",
        )
        services._graph_version_store(graph_id).write_active(updated_config.model_dump(mode="json"))
        normalized_bridges = _normalized_bridge_manifests(updated_config.metadata if isinstance(updated_config.metadata, dict) else {}, {})
        normalized_bridge = next((item for item in normalized_bridges if item.get("id") == clean_bridge_id), {})
        normalized_action = next(
            (
                action
                for action in normalized_bridge.get("actions", [])  # type: ignore[union-attr]
                if isinstance(action, dict) and action.get("id") == descriptor["id"]
            ),
            _normalize_bridge_action(descriptor, workspace=workspace),
        )
        return {
            "ok": True,
            "graph_id": graph_id,
            "bridge_id": clean_bridge_id,
            "action": normalized_action,
            "bridge": normalized_bridge,
            "version": version,
            "execution_scope": "descriptor_only",
            "message": "Bridge action descriptor saved. Hardware execution remains owned by the bridge workspace and Guardian/device gates.",
        }

    def _runtime_bridge_registry_payload(graph_id: str = PRIMARY_RUNTIME_GRAPH_ID) -> dict[str, object]:
        """Return device bridge manifests derived from the active graph metadata."""
        config = services._load_runtime_graph_config(graph_id)
        metadata = config.metadata if isinstance(config.metadata, dict) else {}
        device_state = services._device_state_payload()
        health = device_state.get("health", {}) if isinstance(device_state.get("health"), dict) else {}
        normalized = _normalized_bridge_manifests(metadata, health)
        return {
            "ok": True,
            "graph_id": config.id,
            "graph_version": config.version,
            "bridges": normalized,
            "count": len(normalized),
            "source_endpoints": ["/api/graphs/atr_closed_loop", "/api/bridges", "/api/devices/state"],
        }

    return (
        _save_runtime_bridge_action_descriptor,
        _runtime_bridge_registry_payload,
    )
