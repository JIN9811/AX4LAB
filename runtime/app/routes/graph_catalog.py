"""Graph catalog: AX4LAB web interface."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
import yaml
from typing import Any
from fastapi import HTTPException
from graphs import GraphConfig
from graphs.review_catalog import module_snapshot
from orchestrator.approval_binding import fingerprint
from graphs.generated_adapter import GENERATED_MODULE_HANDLER_ID
from utils.yaml_cache import read_yaml
from app.runtime_requests import PRIMARY_RUNTIME_GRAPH_ID
from app.runtime_requests import RuntimeModuleTemplateRequest, RuntimeGraphDryRunRequest
from app.routes.module_views import _agent_manifest_icon_path, _agent_manifest_short
from app.routes.bridge_descriptors import _graph_config_digest


def _graph_list_item(config: GraphConfig, path: Path) -> dict[str, object]:
    """Return one graph list entry for Runtime IDE selection."""
    metadata = config.metadata if isinstance(config.metadata, dict) else {}
    return {
        "id": config.id,
        "name": config.name,
        "version": config.version,
        "path": str(path),
        "primary": config.id == PRIMARY_RUNTIME_GRAPH_ID,
        "workspace": metadata.get("workspace", ""),
        "template": metadata.get("template", config.id != PRIMARY_RUNTIME_GRAPH_ID),
        "executable_from_runtime_ide": bool(
            metadata.get("executable_from_runtime_ide", config.id == PRIMARY_RUNTIME_GRAPH_ID)
        ),
        "node_count": len(config.nodes),
        "transition_count": len(config.transitions),
    }


def _module_category(module: dict[str, Any]) -> str:
    """Return an operator-facing module category for catalog grouping."""
    metadata = module.get("metadata") if isinstance(module.get("metadata"), dict) else {}
    explicit = str(module.get("category") or metadata.get("category") or "").strip()
    if explicit:
        return explicit
    module_id = str(module.get("id") or "").strip().lower()
    id_categories = {
        "orchestrator": "orchestration",
        "design": "design",
        "specimen": "fabrication",
        "specimen_making": "fabrication",
        "vision": "vision",
        "manipulation": "manipulation",
        "equipment": "equipment",
        "analysis": "analysis",
        "bo": "optimization",
        "knowledge": "knowledge",
        "guardian": "guardian",
    }
    if module_id in id_categories:
        return id_categories[module_id]
    handler = str(module.get("handler") or "")
    tools = module.get("tools") if isinstance(module.get("tools"), list) else []
    if any(str(tool).startswith("printer.") or str(tool).startswith("geometry.") for tool in tools):
        return "fabrication"
    if any(str(tool).startswith("lerobot.") or str(tool).startswith("robot.") for tool in tools):
        return "robotics"
    if any(str(tool).startswith("equipment.") or str(tool).startswith("utm.") for tool in tools):
        return "lab-equipment"
    if any(str(tool).startswith("experiment.") for tool in tools):
        return "analysis-optimization"
    return "runtime"


def _module_list_item(path: Path) -> dict[str, object]:
    """Return one catalog item for Runtime IDE module listing."""
    try:
        raw = read_yaml(path) or {}
    except (OSError, yaml.YAMLError):
        raw = {}
    module = raw.get("module", {}) if isinstance(raw, dict) else {}
    module = module if isinstance(module, dict) else {}
    metadata = module.get("metadata") if isinstance(module.get("metadata"), dict) else {}
    internal_graph = module.get("internal_graph") if isinstance(module.get("internal_graph"), list) else []
    pre_execution = module.get("pre_execution") if isinstance(module.get("pre_execution"), list) else []
    tools = module.get("tools") if isinstance(module.get("tools"), list) else []
    return {
        "id": module.get("id", path.parent.name),
        "label": module.get("label", path.parent.name),
        "handler": module.get("handler", ""),
        "status": module.get("status", "active"),
        "enabled": bool(module.get("enabled", True)),
        "category": _module_category(module),
        "path": str(path),
        "tools": tools,
        "tool_count": len(tools),
        "pre_execution_count": len(pre_execution),
        "internal_graph_count": len(internal_graph),
        "source_path": metadata.get("python_source_path", ""),
        "source_filename": metadata.get("source_filename", ""),
        "pending_handler_registration": bool(metadata.get("pending_handler_registration", False)),
        "generated_adapter_approved": bool(metadata.get("generated_adapter_approved", False)),
        "generated_adapter_handler_id": metadata.get("generated_adapter_handler_id", ""),
        "generated_adapter_path": metadata.get("transformed_python_source_path") or metadata.get("transformed_source_path") or "",
        "runtime_contract": module.get("runtime_contract", {}) if isinstance(module.get("runtime_contract"), dict) else {},
        "device_bridge_contracts": module.get("device_bridge_contracts", []) if isinstance(module.get("device_bridge_contracts"), list) else [],
        "output_contracts": module.get("output_contracts", []) if isinstance(module.get("output_contracts"), list) else [],
        "io_contract": module.get("io_contract", {}) if isinstance(module.get("io_contract"), dict) else {},
    }


def _runtime_module_template_payload(template_kind: str, req: RuntimeModuleTemplateRequest, safe_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build an inactive draft module template plus its optional ui.yaml payload."""
    kind = str(template_kind or "agent").strip().lower().replace("_", "-")
    if kind not in {"agent", "ui-only", "bridge"}:
        raise HTTPException(status_code=400, detail=f"Unsupported module template kind={template_kind}")
    category = _module_designer_category(req.category or ("runtime" if kind == "ui-only" else kind))
    intended_capability = "bridge" if kind == "bridge" else "allowlisted_agent" if kind == "agent" else "ui_only"
    created_at = datetime.now(timezone.utc).isoformat()
    label = str(req.label or safe_id).strip() or safe_id
    short = _agent_manifest_short(safe_id, label)
    notes = str(req.notes or "Inactive draft module template. Configure contracts, UI descriptors, graph attachment, and validation before enabling.").strip()
    payload: dict[str, Any] = {
        "module": {
            "id": safe_id,
            "label": label,
            "status": "draft",
            "enabled": False,
            "handler": "runtime.step_complete",
            "llm_role": "",
            "editable": True,
            "kind": "ui_only" if kind == "ui-only" else kind,
            "category": category,
            "metadata": {
                "created_from": f"runtime_ide_{kind}_template",
                "created_at": created_at,
                "author": req.author,
                "pending_handler_registration": True,
                "generated_adapter_approved": False,
                "generated_adapter_handler_id": GENERATED_MODULE_HANDLER_ID,
                "template_kind": kind,
                "draft_preview_only": True,
            },
            "execution": {
                "capability": "ui_only",
                "intended_capability": intended_capability,
                "active": False,
            },
            "graph": {
                "attached": False,
                "stage": None,
                "node_id": None,
            },
            "safety": {
                "live_requires_validation": True,
                "dry_run_supported": True,
                "requires_human_approval": True,
            },
            "tools": [],
            "pre_execution": [],
            "internal_graph": [
                {"id": "01_define_contract", "label": "Define IO Contract", "kind": "draft_step"},
                {"id": "02_configure_ui", "label": "Configure UI Descriptor", "kind": "draft_step"},
                {"id": "03_attach_graph_after_validation", "label": "Attach Graph After Validation", "kind": "draft_step"},
            ],
            "io_contract": {
                "input": "Draft only; not connected to OrchestratorState.",
                "output": "Draft only; no AgentResult emitted until enabled.",
            },
            "output_contracts": [],
            "runtime_contract": {
                "draft_preview_only": True,
                "execution_blocked_until_graph_attached": True,
            },
            "device_bridge_contracts": [],
            "ui": {
                "cards": [],
                "report_sections": [],
            },
            "notes": notes,
        }
    }
    ui_payload: dict[str, Any] = {
        "ui": {
            "icon": _agent_manifest_icon_path(safe_id),
            "short": short,
            "report_title": label,
            "chat": {"mode": "open_on_demand"},
            "cards": [],
            "report_sections": [],
            "empty_state": f"{label} is an inactive draft. Configure UI and graph attachment before enabling.",
        }
    }
    return payload, ui_payload


def _safe_source_filename(filename: str) -> str:
    """Return a safe Python source filename for module designer uploads."""
    clean = Path(str(filename or "handler.py")).name.strip() or "handler.py"
    safe = "".join(ch if ch.isalnum() or ch in {"-", "_", "."} else "_" for ch in clean)
    if not safe.endswith(".py"):
        safe += ".py"
    return safe


def _extract_json_object(text: str) -> dict[str, Any]:
    """Extract the first JSON object from an LLM response."""
    clean = str(text or "").strip()
    if not clean:
        raise ValueError("empty LLM response")
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", clean, re.DOTALL | re.IGNORECASE)
    if fence:
        clean = fence.group(1).strip()
    else:
        start = clean.find("{")
        end = clean.rfind("}")
        if start >= 0 and end > start:
            clean = clean[start : end + 1]
    data = json.loads(clean)
    if not isinstance(data, dict):
        raise ValueError("LLM response JSON must be an object")
    return data


def _module_designer_category(value: str) -> str:
    """Normalize LLM/user category names for catalog grouping."""
    clean = re.sub(r"[^a-z0-9_-]+", "-", str(value or "").strip().lower()).strip("-")
    aliases = {
        "3dp": "fabrication",
        "printer": "fabrication",
        "printing": "fabrication",
        "robot": "manipulation",
        "robotics": "manipulation",
        "lab-equipment": "equipment",
        "lab": "equipment",
        "bo": "optimization",
        "mbo": "optimization",
        "safety": "guardian",
    }
    return aliases.get(clean, clean or "custom")


def _safe_step_id(value: str, fallback: str) -> str:
    """Return a module-step-safe id."""
    clean = re.sub(r"[^A-Za-z0-9_-]+", "_", str(value or "").strip()).strip("_")
    return clean or fallback


def _normalize_designer_steps(
    raw_steps: Any,
    *,
    default_handler: str,
    handler_registry: set[str],
) -> list[dict[str, object]]:
    """Normalize LLM-generated internal steps into ModuleStep-compatible dictionaries."""
    if not isinstance(raw_steps, list):
        raw_steps = []
    steps: list[dict[str, object]] = []
    for index, item in enumerate(raw_steps[:8], start=1):
        if not isinstance(item, dict):
            continue
        step_id = _safe_step_id(str(item.get("id") or item.get("name") or ""), f"step_{index:02d}")
        label = str(item.get("label") or item.get("name") or step_id).strip() or step_id
        kind = str(item.get("kind") or "internal_step").strip() or "internal_step"
        step: dict[str, object] = {"id": step_id, "label": label, "kind": kind}
        handler = str(item.get("handler") or "").strip()
        if handler and handler in handler_registry:
            step["handler"] = handler
        steps.append(step)
    if steps:
        return steps
    return [
        {"id": "01_review_inputs", "label": "Review Inputs", "kind": "internal_step"},
        {"id": "02_execute_protocol_adapter", "label": "Execute Protocol Adapter", "kind": "internal_step", "handler": default_handler},
        {"id": "03_emit_agent_result", "label": "Emit AgentResult", "kind": "internal_step"},
    ]


def bind_graph_catalog(services):
    def _graph_version_evidence(graph_id: str, config: GraphConfig) -> dict[str, object]:
        """Return traceable graph version/hash evidence for run and event payloads."""
        graph_hash = _graph_config_digest(config)
        matched_version: dict[str, object] = {}
        for item in services._graph_version_store(graph_id).list_versions(graph_id):
            version_id = str(item.get("version_id") or "")
            if not version_id:
                continue
            try:
                version = services._graph_version_store(graph_id).read_version(graph_id, version_id)
                version_graph = GraphConfig.model_validate(version.get("graph") or {})
            except Exception:
                continue
            if _graph_config_digest(version_graph) == graph_hash:
                matched_version = version
                break
        metadata = matched_version.get("metadata") if isinstance(matched_version.get("metadata"), dict) else {}
        return {
            "graph_id": graph_id,
            "graph_hash": graph_hash,
            "graph_version": str(matched_version.get("version_id") or metadata.get("version_id") or "active"),
            "graph_version_id": str(matched_version.get("version_id") or metadata.get("version_id") or ""),
            "graph_version_path": str(matched_version.get("path") or ""),
            "graph_version_created_at": str(metadata.get("created_at") or ""),
            "graph_version_author": str(metadata.get("author") or ""),
            "graph_version_reason": str(metadata.get("reason") or ""),
        }

    def _record_graph_dry_run(
        *,
        config: GraphConfig,
        options: RuntimeGraphDryRunRequest,
        sequence: list[dict[str, object]],
        compiled_graph: dict[str, object],
        revision: dict | None = None,
    ) -> dict[str, object]:
        """Store the latest successful active-config dry-run evidence for live run gates."""
        revision = revision or services._ide_revision(config)
        record = {
            "graph_id": config.id,
            "digest": revision["graph_digest"],
            "module_digests": revision["module_digests"],
            "module_snapshot_hash": fingerprint(module_snapshot(services.RUNTIME_MODULE_ROOT, config)),
            "dry_run_at": datetime.now(timezone.utc).isoformat(),
            "start_stage": options.start_stage,
            "max_steps": options.max_steps,
            "step_count": len(sequence),
            "compiled_graph": compiled_graph,
            "live_gate_recorded": True,
        }
        services._RUNTIME_GRAPH_DRY_RUN_RECORDS[config.id] = record
        return record

    def _graph_dry_run_evidence(
        *,
        config: GraphConfig,
        compiled_graph: dict[str, object],
        options: RuntimeGraphDryRunRequest | None = None,
        record_live_gate: bool = False,
    ) -> dict[str, object]:
        """Build non-device graph dry-run evidence, optionally recording the live gate."""
        run_options = options or RuntimeGraphDryRunRequest(start_stage="idle", max_steps=24)
        sequence = services._graph_dry_run_sequence(config, max_steps=run_options.max_steps, start_stage=run_options.start_stage)
        if record_live_gate:
            dry_run_record = _record_graph_dry_run(
                config=config,
                options=run_options,
                sequence=sequence,
                compiled_graph=compiled_graph,
            )
        else:
            dry_run_record = {
                "graph_id": config.id,
                "digest": _graph_config_digest(config),
                "dry_run_at": datetime.now(timezone.utc).isoformat(),
                "start_stage": run_options.start_stage,
                "max_steps": run_options.max_steps,
                "step_count": len(sequence),
                "compiled_graph": compiled_graph,
                "draft": True,
                "live_gate_recorded": False,
            }
        return {
            "ok": True,
            "graph_id": config.id,
            "errors": [],
            "start_stage": run_options.start_stage,
            "sequence": sequence,
            "compiled_graph": compiled_graph,
            "dry_run_record": dry_run_record,
        }

    def _graph_live_dry_run_gate(config: GraphConfig) -> tuple[bool, dict[str, object]]:
        """Return whether the active graph has a matching dry-run record for live execution."""
        record = services._RUNTIME_GRAPH_DRY_RUN_RECORDS.get(config.id, {})
        if not record:
            return False, {}
        revision = services._ide_revision(config)
        return (record.get("digest") == revision["graph_digest"]
                and record.get("module_digests") == revision["module_digests"]), record

    def _module_config_payload(module_id: str) -> dict[str, object]:
        """Read one allowlisted module config by id."""
        safe_module = module_id.strip().replace("/", "_").replace("..", "_")
        module_path = services.RUNTIME_MODULE_ROOT / safe_module / "module.yaml"
        if not module_path.exists():
            raise HTTPException(status_code=404, detail=f"Unknown module_id={module_id}")
        raw = read_yaml(module_path) or {}
        return raw if isinstance(raw, dict) else {}

    def _registered_tool_names() -> set[str]:
        """Return tool registry names without letting registry failures break module design."""
        try:
            return set(services.controller._deps.agent_context.tools.list_tools())
        except Exception:
            return set()

    return (
        _graph_version_evidence,
        _record_graph_dry_run,
        _graph_dry_run_evidence,
        _graph_live_dry_run_gate,
        _module_config_payload,
        _registered_tool_names,
    )
