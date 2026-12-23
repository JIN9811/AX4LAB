"""Ui descriptors: AX4LAB web interface."""

from __future__ import annotations

import copy
import re
from pathlib import Path
from urllib.parse import urlparse
from typing import Any
from fastapi import FastAPI, HTTPException
from fastapi.routing import APIRoute
from app.live_presentation import validate_live
from graphs import ModuleConfigStore


_UI_DESCRIPTOR_CHART_ALIASES = {
    "mini_bar_chart": "mini_bar_chart",
    "mini-bars": "mini_bar_chart",
    "mini_bars": "mini_bar_chart",
    "bar_chart": "mini_bar_chart",
    "bar": "mini_bar_chart",
    "scatter_plot": "scatter_plot",
    "scatter": "scatter_plot",
    "xy_scatter": "scatter_plot",
    "line_chart": "line_chart",
    "line": "line_chart",
    "sparkline": "line_chart",
    "trend_line": "line_chart",
    "table": "table",
    "data_table": "table",
    "descriptor_table": "table",
    "heatmap": "heatmap",
    "matrix": "heatmap",
    "cell_heatmap": "heatmap",
    "compound_chart": "compound_chart",
    "compound": "compound_chart",
    "chart_grid": "compound_chart",
    "dashboard_grid": "compound_chart",
    "panel_grid": "compound_chart",
}


_UI_DESCRIPTOR_ACTION_KINDS = {"link", "navigation", "workspace", "api"}


_UI_DESCRIPTOR_PHYSICAL_ACTION_KINDS = {"device", "physical", "hardware", "actuator"}


_UI_DESCRIPTOR_SAFE_ROUTES = (
    "/",
    "/live",
    "/planning",
    "/ide",
    "/module-management",
    "/printer",
    "/lerobot",
    "/bo",
    "/equipment/windows",
)


def _safe_ui_descriptor_navigation_url(value: object) -> tuple[str, str]:
    """Return a safe internal GUI route or a stable block reason."""
    url = str(value or "").strip()
    if not url:
        return "", "empty_url_not_allowed"
    if not url.startswith("/") or url.startswith("//") or re.search(r"[\x00-\x1f]", url):
        return url, "external_url_not_allowed"
    if re.match(r"^/api/", url, flags=re.IGNORECASE):
        return url, "api_endpoint_not_allowed_in_ui_descriptor"
    for prefix in _UI_DESCRIPTOR_SAFE_ROUTES:
        if url == prefix or url.startswith(f"{prefix}?") or url.startswith(f"{prefix}#"):
            return url, ""
    return url, "route_not_allowlisted"


def _infer_ui_descriptor_handoff_workspace(api_url: str) -> str:
    """Infer a safe workspace route for API actions that must not run from cards."""
    route_path = urlparse(str(api_url or "").strip()).path
    mapping = (
        ("/api/equipment/windows", "/equipment/windows"),
        ("/api/printer", "/printer"),
        ("/api/lerobot", "/lerobot"),
        ("/api/bo", "/bo"),
        ("/api/modules", "/module-management"),
        ("/api/graphs", "/ide"),
        ("/api/bridges", "/ide"),
    )
    for prefix, workspace in mapping:
        if route_path.startswith(prefix):
            return workspace
    return ""


def _coerce_ui_descriptor_bool(value: object) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value == 1
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return False


_UI_DESCRIPTOR_ALLOWED_SPANS = {3, 4, 5, 6, 7, 8, 9, 12}


_UI_DESCRIPTOR_DENSITIES = {"normal", "compact", "dense", "comfortable"}


_UI_DESCRIPTOR_PRIORITIES = {"normal", "low", "high", "critical"}


_UI_DESCRIPTOR_MOBILE_BEHAVIORS = {"stack", "compact", "hide", "scroll"}


_UI_DESCRIPTOR_RENDERER_IDS = {
    "descriptor",
    "generic",
    "module",
    "objective_reference",
    "orchestrator_reference",
    "design_reference",
    "specimen_reference",
    "vision_reference",
    "manipulation_reference",
    "equipment_reference",
    "analysis_reference",
    "knowledge_reference",
    "bo_reference",
    "guardian_reference",
}


def _coerce_ui_descriptor_choice(value: object, allowed: set[str], default: str) -> str:
    clean = str(value or "").strip().lower().replace("-", "_")
    return clean if clean in allowed else default


def _coerce_ui_descriptor_span(value: object, default: int) -> int:
    try:
        span = int(float(str(value).strip()))
    except (TypeError, ValueError):
        span = default
    return span if span in _UI_DESCRIPTOR_ALLOWED_SPANS else default


def _coerce_ui_descriptor_renderer_id(value: object, default: str = "descriptor") -> tuple[str, str]:
    raw = str(value or "").strip().lower().replace("-", "_")
    clean = re.sub(r"[^a-z0-9_:.]+", "_", raw)[:80].strip("_")
    if not clean:
        return default, ""
    if clean in _UI_DESCRIPTOR_RENDERER_IDS:
        return clean, ""
    return default, f"unsupported_renderer_id:{clean}"


def _normalize_ui_descriptor_renderer(ui: dict[str, Any]) -> dict[str, Any]:
    """Normalize optional custom renderer ids without granting execution rights."""
    raw = ui.get("renderer")
    dashboard_raw: object = None
    report_raw: object = None
    fallback_raw: object = None
    declared = False
    if isinstance(raw, dict):
        dashboard_raw = raw.get("dashboard") or raw.get("dashboard_renderer") or raw.get("dashboardRenderer")
        report_raw = raw.get("report") or raw.get("report_renderer") or raw.get("reportRenderer")
        fallback_raw = raw.get("fallback") or raw.get("fallback_renderer") or raw.get("fallbackRenderer") or "descriptor"
        declared = any(value is not None for value in (dashboard_raw, report_raw, fallback_raw))
    else:
        dashboard_raw = raw or ui.get("custom_renderer") or ui.get("customRenderer") or ui.get("dashboard_renderer") or ui.get("dashboardRenderer")
        report_raw = ui.get("report_renderer") or ui.get("reportRenderer") or dashboard_raw
        fallback_raw = "descriptor"
        declared = dashboard_raw is not None or report_raw is not None
    if not declared:
        return {}

    dashboard, dashboard_reason = _coerce_ui_descriptor_renderer_id(dashboard_raw, "descriptor")
    report, report_reason = _coerce_ui_descriptor_renderer_id(report_raw, dashboard)
    fallback, fallback_reason = _coerce_ui_descriptor_renderer_id(fallback_raw, "descriptor")
    reasons = [reason for reason in (dashboard_reason, report_reason, fallback_reason) if reason]
    return {
        "dashboard": dashboard,
        "report": report,
        "fallback": fallback,
        "supported": not reasons,
        "execution_scope": "presentation_only",
        "blocked_reason": ";".join(reasons),
    }


def _normalize_ui_descriptor_layout_intent(item: dict[str, Any], *, default_span: int) -> dict[str, Any]:
    """Normalize presentation-only layout intent for descriptor cards/sections."""
    has_layout = any(
        key in item
        for key in ("span", "density", "priority", "mobile_behavior", "mobileBehavior", "layout_intent", "layoutIntent")
    )
    raw_intent = item.get("layout_intent") if isinstance(item.get("layout_intent"), dict) else {}
    if not raw_intent and isinstance(item.get("layoutIntent"), dict):
        raw_intent = item.get("layoutIntent") or {}
    if raw_intent:
        has_layout = True
    if not has_layout:
        return item

    span = _coerce_ui_descriptor_span(raw_intent.get("span", item.get("span")), default_span)
    density = _coerce_ui_descriptor_choice(raw_intent.get("density", item.get("density")), _UI_DESCRIPTOR_DENSITIES, "normal")
    priority = _coerce_ui_descriptor_choice(raw_intent.get("priority", item.get("priority")), _UI_DESCRIPTOR_PRIORITIES, "normal")
    mobile_behavior = _coerce_ui_descriptor_choice(
        raw_intent.get("mobile_behavior", raw_intent.get("mobileBehavior", item.get("mobile_behavior", item.get("mobileBehavior")))),
        _UI_DESCRIPTOR_MOBILE_BEHAVIORS,
        "stack",
    )
    item["span"] = span
    item["density"] = density
    item["priority"] = priority
    item["mobile_behavior"] = mobile_behavior
    item["layout_intent"] = {
        "span": span,
        "density": density,
        "priority": priority,
        "mobile_behavior": mobile_behavior,
    }
    item.pop("layoutIntent", None)
    item.pop("mobileBehavior", None)
    return item


def _normalize_ui_descriptor_chart(chart: object, *, _depth: int = 0) -> dict[str, Any]:
    """Normalize a presentation-only chart descriptor without adding execution rights."""
    if not isinstance(chart, dict):
        return {}
    normalized = copy.deepcopy(chart)
    raw_type = str(normalized.get("type") or normalized.get("chart") or "").strip().lower()
    render_mode = _UI_DESCRIPTOR_CHART_ALIASES.get(raw_type)
    if not render_mode:
        normalized["type"] = raw_type or "unknown"
        normalized["supported"] = False
        normalized["render_mode"] = "unsupported"
        normalized["blocked_reason"] = "unsupported_chart_type"
        return normalized
    normalized["type"] = render_mode
    normalized["supported"] = True
    normalized["render_mode"] = render_mode
    if render_mode == "compound_chart":
        panels = normalized.get("panels")
        if not isinstance(panels, list):
            panels = normalized.get("items")
        clean_panels: list[dict[str, Any]] = []
        if isinstance(panels, list):
            for index, panel_item in enumerate(panels):
                if not isinstance(panel_item, dict):
                    continue
                panel = copy.deepcopy(panel_item)
                panel_id = str(panel.get("id") or panel.get("key") or f"panel_{index + 1}").strip()
                panel["id"] = re.sub(r"[^a-zA-Z0-9_.:-]+", "_", panel_id)[:80] or f"panel_{index + 1}"
                panel.setdefault("title", str(panel.get("label") or panel["id"]).replace("_", " ").title())
                child_chart = panel.get("chart") if isinstance(panel.get("chart"), dict) else {}
                panel["chart"] = (
                    _normalize_ui_descriptor_chart(child_chart, _depth=_depth + 1)
                    if _depth < 2
                    else {
                        "type": "unknown",
                        "supported": False,
                        "render_mode": "unsupported",
                        "blocked_reason": "compound_chart_nesting_limit",
                    }
                )
                clean_panels.append(panel)
        normalized["panels"] = clean_panels
        layout = str(normalized.get("layout") or "").strip().lower()
        normalized["layout"] = layout if layout in {"one_column", "two_column", "three_column", "compact"} else "two_column"
        normalized.setdefault("limit", 6)
        return normalized
    if render_mode == "scatter_plot":
        points = normalized.get("points")
        clean_points: list[dict[str, Any]] = []
        if isinstance(points, list):
            for index, point in enumerate(points):
                if not isinstance(point, dict):
                    continue
                row = copy.deepcopy(point)
                row.setdefault("label", str(row.get("id") or f"point {index + 1}"))
                if "x" not in row:
                    row["x"] = row.get("x_selector", row.get("selector_x"))
                if "y" not in row:
                    row["y"] = row.get("y_selector", row.get("selector_y"))
                if "value" not in row:
                    row["value"] = row.get("value_selector", row.get("y"))
                row.setdefault("tone", normalized.get("tone", "info"))
                clean_points.append(row)
        normalized["points"] = clean_points
        normalized.setdefault("x_label", "x")
        normalized.setdefault("y_label", "y")
        return normalized
    if render_mode == "line_chart":
        points = normalized.get("points")
        if not isinstance(points, list):
            points = normalized.get("items")
        clean_points: list[dict[str, Any]] = []
        if isinstance(points, list):
            for index, point in enumerate(points):
                if not isinstance(point, dict):
                    continue
                row = copy.deepcopy(point)
                row.setdefault("label", str(row.get("id") or f"point {index + 1}"))
                if "value" not in row:
                    row["value"] = row.get("value_selector", row.get("selector"))
                row.setdefault("tone", normalized.get("tone", "info"))
                clean_points.append(row)
        normalized["points"] = clean_points
        normalized.setdefault("x_label", "step")
        normalized.setdefault("y_label", "value")
        return normalized
    if render_mode == "table":
        columns = normalized.get("columns")
        clean_columns: list[dict[str, Any]] = []
        if isinstance(columns, list):
            for index, column in enumerate(columns):
                if not isinstance(column, dict):
                    continue
                col = copy.deepcopy(column)
                col_id = str(col.get("id") or col.get("key") or f"column_{index + 1}").strip()
                col["id"] = re.sub(r"[^a-zA-Z0-9_.:-]+", "_", col_id)[:80] or f"column_{index + 1}"
                col.setdefault("label", str(col.get("title") or col["id"]).replace("_", " ").title())
                if "selector" not in col and "value_selector" in col:
                    col["selector"] = col.get("value_selector")
                clean_columns.append(col)
        rows = normalized.get("rows")
        if not isinstance(rows, list):
            rows = normalized.get("items")
        clean_rows: list[dict[str, Any]] = []
        if isinstance(rows, list):
            for index, row_item in enumerate(rows):
                if not isinstance(row_item, dict):
                    continue
                row = copy.deepcopy(row_item)
                row.setdefault("id", str(row.get("label") or f"row_{index + 1}"))
                row.setdefault("label", str(row.get("title") or row.get("id") or f"row {index + 1}"))
                clean_rows.append(row)
        normalized["columns"] = clean_columns
        normalized["rows"] = clean_rows
        normalized.setdefault("limit", 12)
        return normalized
    if render_mode == "heatmap":
        cells = normalized.get("cells")
        clean_cells: list[dict[str, Any]] = []
        if isinstance(cells, list):
            for index, cell_item in enumerate(cells):
                if not isinstance(cell_item, dict):
                    continue
                cell = copy.deepcopy(cell_item)
                cell.setdefault("row", str(cell.get("y") or cell.get("row_id") or f"row_{index + 1}"))
                cell.setdefault("column", str(cell.get("x") or cell.get("column_id") or f"column_{index + 1}"))
                if "value" not in cell:
                    cell["value"] = cell.get("value_selector", cell.get("selector"))
                cell.setdefault("tone", normalized.get("tone", "info"))
                clean_cells.append(cell)
        normalized["cells"] = clean_cells
        normalized.setdefault("x_label", "column")
        normalized.setdefault("y_label", "row")
        normalized.setdefault("limit", 48)
        return normalized
    items = normalized.get("items")
    clean_items: list[dict[str, Any]] = []
    if isinstance(items, list):
        for index, item in enumerate(items):
            if not isinstance(item, dict):
                continue
            row = copy.deepcopy(item)
            row.setdefault("label", str(row.get("id") or f"item {index + 1}"))
            if "value" not in row:
                if "value_selector" in row:
                    row["value"] = row.get("value_selector")
                elif "selector" in row:
                    row["value"] = row.get("selector")
            if "max" not in row and "max_selector" in row:
                row["max"] = row.get("max_selector")
            row.setdefault("tone", normalized.get("tone", "info"))
            clean_items.append(row)
    normalized["items"] = clean_items
    return normalized


def install_ui_descriptors(app: FastAPI, services):
    def _safe_ui_descriptor_api_endpoint_url(value: object, *, method: str = "GET") -> tuple[str, str]:
        """Return a safe internal API route for the declared method or a stable block reason."""
        url = str(value or "").strip()
        if not url:
            return "", "empty_url_not_allowed"
        if not url.startswith("/api/") or url.startswith("//") or re.search(r"[\x00-\x1f]", url):
            return url, "api_endpoint_not_allowed_in_ui_descriptor"
        route_path = urlparse(url).path
        desired_method = str(method or "GET").strip().upper()
        for route in app.routes:
            if not isinstance(route, APIRoute):
                continue
            if desired_method not in route.methods:
                continue
            if route.path_regex.match(route_path):
                return url, ""
        return url, "api_endpoint_not_found_or_method_not_allowed"

    def _safe_ui_descriptor_api_url(value: object) -> tuple[str, str]:
        """Return a safe read-only GET API route or a stable block reason."""
        return _safe_ui_descriptor_api_endpoint_url(value, method="GET")

    def _normalize_ui_descriptor_actions(actions: object) -> list[dict[str, Any]]:
        """Annotate descriptor actions so backend and frontend share the same safety boundary."""
        normalized: list[dict[str, Any]] = []
        if not isinstance(actions, list):
            return normalized
        for index, action in enumerate(actions):
            if not isinstance(action, dict):
                continue
            item = copy.deepcopy(action)
            item.setdefault("id", f"action_{index + 1}")
            item.setdefault("label", str(item.get("title") or item.get("id") or f"Action {index + 1}"))
            kind = str(item.get("kind") or "link").strip().lower()
            item["kind"] = kind
            method = str(item.get("method") or "GET").strip().upper()
            item["method"] = method
            item["read_only"] = _coerce_ui_descriptor_bool(item.get("read_only"))
            item["requires_confirmation"] = _coerce_ui_descriptor_bool(item.get("requires_confirmation"))
            if kind in _UI_DESCRIPTOR_PHYSICAL_ACTION_KINDS:
                raw_url = str(item.get("url") or item.get("href") or item.get("route") or item.get("path") or "").strip()
                if raw_url.startswith("/") and not raw_url.startswith("//") and not re.search(r"[\x00-\x1f]", raw_url):
                    item["url"] = raw_url
                item["safe_navigation"] = False
                item["live_card_runnable"] = False
                item["handoff_required"] = False
                item["handoff_workspace"] = ""
                item["execution_scope"] = "blocked"
                item["blocked_reason"] = "physical_device_action_requires_bridge_workspace"
                normalized.append(item)
                continue
            if kind == "api":
                url, block_reason = _safe_ui_descriptor_api_endpoint_url(
                    item.get("url") or item.get("href") or item.get("route") or item.get("path"),
                    method=method,
                )
                if url:
                    item["url"] = url
                handoff_workspace_raw = (
                    item.get("handoff_workspace")
                    or item.get("workspace")
                    or _infer_ui_descriptor_handoff_workspace(url)
                )
                handoff_workspace, workspace_block_reason = _safe_ui_descriptor_navigation_url(handoff_workspace_raw)
                callable_read_only = (
                    not block_reason
                    and method == "GET"
                    and item["read_only"]
                    and not item["requires_confirmation"]
                )
                needs_handoff = (
                    not block_reason
                    and not callable_read_only
                    and bool(handoff_workspace)
                    and not workspace_block_reason
                )
                if callable_read_only:
                    item["safe_navigation"] = False
                    item["live_card_runnable"] = True
                    item["handoff_required"] = False
                    item["handoff_workspace"] = ""
                    item["execution_scope"] = "read_only_api"
                    item["blocked_reason"] = ""
                elif needs_handoff:
                    item["safe_navigation"] = False
                    item["live_card_runnable"] = False
                    item["handoff_required"] = True
                    item["handoff_workspace"] = handoff_workspace
                    item["execution_scope"] = "workspace_handoff"
                    item["blocked_reason"] = "workspace_handoff_required"
                else:
                    if workspace_block_reason and not block_reason and handoff_workspace_raw:
                        block_reason = f"workspace_handoff_{workspace_block_reason}"
                    elif method != "GET" and not block_reason:
                        block_reason = "api_action_must_be_get"
                    elif not item["read_only"] and not block_reason:
                        block_reason = "api_action_must_be_read_only"
                    elif item["requires_confirmation"] and not block_reason:
                        block_reason = "api_action_confirmation_not_allowed"
                    item["safe_navigation"] = False
                    item["live_card_runnable"] = False
                    item["handoff_required"] = False
                    item["handoff_workspace"] = ""
                    item["execution_scope"] = "blocked"
                    item["blocked_reason"] = block_reason or "api_action_not_runnable"
                normalized.append(item)
                continue
            url, block_reason = _safe_ui_descriptor_navigation_url(
                item.get("url") or item.get("href") or item.get("route") or item.get("path")
            )
            if url:
                item["url"] = url
            if kind not in _UI_DESCRIPTOR_ACTION_KINDS:
                block_reason = "unsupported_action_kind"
            if block_reason:
                item["safe_navigation"] = False
                item["live_card_runnable"] = False
                item["execution_scope"] = "blocked"
                item["blocked_reason"] = block_reason
            else:
                item["safe_navigation"] = True
                item["live_card_runnable"] = False
                item["execution_scope"] = "navigation_only"
                item["blocked_reason"] = ""
            normalized.append(item)
        return normalized

    def _normalize_module_ui_descriptor(ui: dict[str, Any], *, owner: str = "", strict: bool = False) -> dict[str, Any]:
        """Normalize module-local UI metadata while keeping it presentation-only."""
        normalized = copy.deepcopy(ui) if isinstance(ui, dict) else {}
        if "live" in normalized:
            try:
                normalized["live"] = validate_live(owner, normalized["live"])
            except ValueError as exc:
                if strict:
                    raise HTTPException(status_code=422, detail=str(exc)) from exc
                normalized.pop("live")
        renderer = _normalize_ui_descriptor_renderer(normalized)
        if renderer:
            normalized["renderer"] = renderer
        for legacy_key in ("custom_renderer", "customRenderer", "dashboard_renderer", "dashboardRenderer", "report_renderer", "reportRenderer"):
            normalized.pop(legacy_key, None)
        for collection_key in ("cards", "report_sections"):
            collection = normalized.get(collection_key)
            if not isinstance(collection, list):
                continue
            clean_collection: list[dict[str, Any]] = []
            for descriptor in collection:
                if not isinstance(descriptor, dict):
                    continue
                item = copy.deepcopy(descriptor)
                item = _normalize_ui_descriptor_layout_intent(
                    item,
                    default_span=4 if collection_key == "cards" else 6,
                )
                if "chart" in item:
                    item["chart"] = _normalize_ui_descriptor_chart(item.get("chart"))
                if "actions" in item:
                    item["actions"] = _normalize_ui_descriptor_actions(item.get("actions"))
                clean_collection.append(item)
            normalized[collection_key] = clean_collection
        return normalized

    def _module_ui_path(module_id: str) -> Path:
        """Return the module-local ui.yaml path after validating the module id."""
        safe_module = ModuleConfigStore.safe_module_id(module_id)
        module_path = services.RUNTIME_MODULE_ROOT / safe_module / "module.yaml"
        if not module_path.exists():
            raise HTTPException(status_code=404, detail=f"Unknown module_id={module_id}")
        return services.RUNTIME_MODULE_ROOT / safe_module / "ui.yaml"

    return (
        _normalize_module_ui_descriptor,
        _module_ui_path,
    )
