"""Runtime modules: AX4LAB web interface."""

from __future__ import annotations

import copy
import os
from datetime import datetime, timezone
import yaml
from typing import Any
from fastapi import Body, FastAPI, HTTPException
from graphs import ModuleConfigStore
from graphs.generated_adapter import (
    GENERATED_MODULE_HANDLER_ID,
    generated_adapter_enabled,
    generated_adapter_path,
    review_generated_adapter,
)
from app.runtime_requests import PRIMARY_RUNTIME_GRAPH_ID
from app.runtime_requests import (
    RuntimeModuleSaveRequest,
    RuntimeModuleCreateRequest,
    RuntimeModuleTemplateRequest,
    RuntimeModuleUiSaveRequest,
)
from app.routes.module_management import _module_management_runtime_effect
from app.routes.graph_catalog import (
    _module_designer_category,
    _module_list_item,
    _normalize_designer_steps,
    _runtime_module_template_payload,
    _safe_source_filename,
)
from app.routes.module_execution import _module_dry_run_summary


def install_runtime_modules(app: FastAPI, services):
    def _module_baseline(module_id: str) -> tuple[dict, str]:
        with services._module_config_store().locked():
            return services._module_config_payload(module_id), services._module_file_digest(module_id)

    def _require_module_revision(module_id: str, expected: str | None) -> None:
        if expected is None:
            return
        actual = services._module_file_digest(module_id)
        if expected != actual:
            raise HTTPException(status_code=409, detail={
                "code": "MODULE_REVISION_CONFLICT", "module_id": module_id, "module_digest": actual,
                "message": "Module changed. Keep your draft and review the latest version before retrying.",
            })

    @app.get("/api/modules/management-state")
    async def get_runtime_module_management_state() -> dict[str, object]:
        """Return module management workspace load state."""
        modules = [_module_list_item(path) for path in sorted(services.RUNTIME_MODULE_ROOT.glob("*/module.yaml"))]
        known_ids = {str(module.get("id")) for module in modules}
        services._RUNTIME_MODULE_MANAGEMENT_LOADED.intersection_update(known_ids)
        return {"ok": True, "loaded_module_ids": sorted(services._RUNTIME_MODULE_MANAGEMENT_LOADED), "modules": modules}

    @app.post("/api/modules")
    async def create_runtime_module(req: RuntimeModuleCreateRequest) -> dict[str, object]:
        """Create a cataloged Runtime IDE module from an uploaded Python file via the active LLM backend."""
        if services.controller.snapshot().get("is_running"):
            raise HTTPException(status_code=409, detail="Cannot create runtime module while a run is active.")
        try:
            safe_id = ModuleConfigStore.safe_module_id(req.module_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        module_dir = services.RUNTIME_MODULE_ROOT / safe_id
        module_path = module_dir / "module.yaml"
        if module_path.exists():
            raise HTTPException(status_code=409, detail=f"Module already exists: {safe_id}")

        handler_registry = set(services._runtime_graph_handler_registry().names())
        registered_tools = services._registered_tool_names()
        warnings: list[str] = []
        transform_payload: dict[str, Any] = {}
        transformed_source = ""

        if req.transform_with_llm:
            transform_payload = await services._transform_module_source_with_model(req, safe_id)
            transformed_source = str(transform_payload.get("transformed_source") or "").strip()
        else:
            transformed_source = str(req.source_text or "").strip()
            if not transformed_source:
                raise HTTPException(status_code=400, detail="source_text is required when transform_with_llm is false.")
            warnings.append("LLM transform was disabled; module is stored as a protocol-pending source artifact.")

        requested_handler = str(req.handler or "").strip()
        suggested_handler = str(transform_payload.get("handler") or "").strip()
        if requested_handler and requested_handler != "runtime.step_complete" and requested_handler in handler_registry:
            handler = requested_handler
        elif suggested_handler in handler_registry:
            handler = suggested_handler
        elif requested_handler in handler_registry:
            handler = requested_handler
        else:
            handler = "runtime.step_complete"
            if requested_handler or suggested_handler:
                warnings.append(f"Unsupported handler ignored: requested={requested_handler or '-'} suggested={suggested_handler or '-'}")

        category = _module_designer_category(str(transform_payload.get("category") or req.category or "custom"))
        label = str(transform_payload.get("label") or req.label or safe_id).strip() or safe_id
        llm_role = str(req.llm_role or transform_payload.get("llm_role") or "").strip()
        notes = str(transform_payload.get("notes") or req.notes or "Created from Runtime IDE Module Designer.").strip()

        suggested_tools = transform_payload.get("tools") if isinstance(transform_payload.get("tools"), list) else []
        raw_tools = [*req.tools, *[str(tool) for tool in suggested_tools]]
        tools: list[str] = []
        rejected_tools: list[str] = []
        for tool in raw_tools:
            clean = str(tool).strip()
            if not clean or clean in tools:
                continue
            if registered_tools and clean not in registered_tools:
                rejected_tools.append(clean)
                continue
            tools.append(clean)
        if rejected_tools:
            warnings.append(f"Unregistered tools omitted: {', '.join(rejected_tools[:8])}")

        internal_graph = _normalize_designer_steps(
            transform_payload.get("internal_graph"),
            default_handler=handler,
            handler_registry=handler_registry,
        )

        original_source_name = _safe_source_filename(req.source_filename or f"{safe_id}_original.py")
        if original_source_name == "handler.py":
            original_source_name = "source_original.py"
        original_path = module_dir / original_source_name
        transformed_path = module_dir / "handler.py"
        designer_model = str(
            transform_payload.get("_used_model")
            or req.transform_model
            or os.getenv("AUTONOMOUS_MODULE_DESIGNER_MODEL", "")
            or "module_designer_route"
        )

        metadata: dict[str, object] = {
            "category": category,
            "created_from": "runtime_ide_module_designer",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "source_filename": original_source_name,
            "python_source_path": str(original_path) if req.source_text.strip() else "",
            "transformed_python_source_path": str(transformed_path),
            "transformed_by_model": designer_model if req.transform_with_llm else "operator_disabled_llm_transform",
            "source_truncated_for_prompt": bool(transform_payload.get("_source_truncated_for_prompt", False)),
            "pending_handler_registration": handler == "runtime.step_complete",
            "generated_adapter_approved": False,
            "generated_adapter_handler_id": GENERATED_MODULE_HANDLER_ID,
            "protocol_contract": "AgentResult / OrchestratorState / AgentContext / ToolRegistry",
            "warnings": warnings,
        }
        if rejected_tools:
            metadata["rejected_tools"] = rejected_tools

        payload = {
            "module": {
                "id": safe_id,
                "label": label,
                "handler": handler,
                "llm_role": llm_role,
                "editable": True,
                "category": category,
                "metadata": metadata,
                "safety": {"live_requires_validation": True, "dry_run_supported": True, "requires_human_approval": handler == "runtime.step_complete"},
                "tools": tools,
                "pre_execution": [],
                "internal_graph": internal_graph,
                "io_contract": {
                    "input": "OrchestratorState",
                    "output": "AgentResult.data merged into OrchestratorState",
                    "adapter_signature": "async run(state: OrchestratorState, ctx: AgentContext) -> AgentResult",
                },
                "notes": notes,
            }
        }
        errors = services._validate_module_payload(safe_id, payload)
        if errors:
            return {"ok": False, "module_id": safe_id, "errors": errors, "warnings": warnings, "module": payload}

        store = services._module_config_store()
        dry_run = services._module_dry_run_evidence(safe_id, payload)
        with store.locked(editing=True):
            if services.controller.snapshot().get("is_running"):
                raise HTTPException(status_code=409, detail="A run started during module generation.")
            if module_path.exists():
                raise HTTPException(status_code=409, detail=f"Module already exists: {safe_id}")
            module_dir.mkdir(parents=True, exist_ok=True)
            if req.source_text.strip():
                original_path.write_text(req.source_text, encoding="utf-8")
            transformed_path.write_text(transformed_source + "\n", encoding="utf-8")
            version = store.save_version(safe_id, payload, reason="runtime_ide_module_designer_create", author="runtime_ide")
            store.write_active(safe_id, payload)
            digest = services._module_file_digest(safe_id)
        return {
            "ok": True,
            "module_id": safe_id,
            "module_digest": digest,
            "errors": [],
            "warnings": warnings,
            "version": version,
            "module": payload,
            "dry_run": dry_run,
            "catalog_item": _module_list_item(module_path),
            "transform": {
                "model": designer_model if req.transform_with_llm else "disabled",
                "category": category,
                "handler": handler,
                "transformed_source_path": str(transformed_path),
                "pending_handler_registration": handler == "runtime.step_complete",
                "generated_adapter_approved": False,
                "generated_adapter_handler_id": GENERATED_MODULE_HANDLER_ID,
            },
        }

    @app.post("/api/modules/templates/{template_kind}")
    async def create_runtime_module_template(template_kind: str, req: RuntimeModuleTemplateRequest) -> dict[str, object]:
        """Create an inactive draft module template for Runtime IDE preview/editing."""
        if services.controller.snapshot().get("is_running"):
            raise HTTPException(status_code=409, detail="Cannot create runtime module template while a run is active.")
        try:
            safe_id = ModuleConfigStore.safe_module_id(req.module_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        module_dir = services.RUNTIME_MODULE_ROOT / safe_id
        module_path = module_dir / "module.yaml"
        ui_path = module_dir / "ui.yaml"
        if module_path.exists():
            raise HTTPException(status_code=409, detail=f"Module already exists: {safe_id}")
        payload, ui_payload = _runtime_module_template_payload(template_kind, req, safe_id)
        errors = services._validate_module_payload(safe_id, payload)
        if errors:
            return {"ok": False, "module_id": safe_id, "errors": errors, "module": payload}
        store = services._module_config_store()
        with store.locked(editing=True):
            if module_path.exists():
                raise HTTPException(status_code=409, detail=f"Module already exists: {safe_id}")
            module_dir.mkdir(parents=True, exist_ok=True)
            ui_path.write_text(yaml.safe_dump(ui_payload, sort_keys=False, allow_unicode=True), encoding="utf-8")
            version = store.save_version(safe_id, payload, reason=f"runtime_module_template_create:{template_kind}", author=req.author)
            store.write_active(safe_id, payload)
        dry_run = services._module_dry_run_evidence(safe_id, payload)
        return {
            "ok": True,
            "module_id": safe_id,
            "template_kind": template_kind,
            "version": version,
            "module": payload,
            "ui": ui_payload,
            "ui_path": str(ui_path),
            "catalog_item": _module_list_item(module_path),
            "manifest": next((item for item in services._runtime_agent_manifests_payload(PRIMARY_RUNTIME_GRAPH_ID, include_unattached=True)["agents"] if item.get("id") == safe_id), {}),
            "dry_run": dry_run,
            "errors": [],
        }

    @app.get("/api/modules/{module_id}")
    async def get_runtime_module(module_id: str) -> dict[str, object]:
        """Return one editable module config."""
        payload, digest = _module_baseline(module_id)
        installed = services._installed_agent_module(module_id)
        catalog = services._module_execution_catalog(module_id)
        normalized = ModuleConfigStore.normalize_payload(dict(payload))
        module = normalized.get("module", {}) if isinstance(normalized, dict) else {}
        compiled = services._compiled_module_execution_graph(module_id, module) if catalog is not None and isinstance(module, dict) else None
        owner = services.controller._deps.agent_registry.get_installed(installed.agent_name) if installed is not None else None
        plan_contract = getattr(owner, "plan_contract", None)
        owner_plan_contract = plan_contract() if callable(plan_contract) else None
        return {
            "ok": True,
            "module": payload,
            "module_digest": digest,
            "execution_catalog": catalog.describe() if catalog is not None else None,
            "execution_graph_revision": compiled.revision if compiled is not None else None,
            "implementation": installed.describe() if installed else None,
            "owner_plan_contract": owner_plan_contract,
            "owner_plan_state": "configured" if isinstance(module, dict) and module.get("owner_plan") is not None else "default",
            "loaded": module_id in services._RUNTIME_MODULE_MANAGEMENT_LOADED,
            "runtime_effect": _module_management_runtime_effect(),
            "lifecycle": services._module_management_lifecycle(module_id, payload),
        }

    @app.get("/api/modules/{module_id}/ui")
    async def get_runtime_module_ui(module_id: str) -> dict[str, object]:
        """Return one module-local UI descriptor."""
        ui_path = services._module_ui_path(module_id)
        ui, path = services._module_ui_payload(module_id)
        return {
            "ok": True,
            "module_id": ModuleConfigStore.safe_module_id(module_id),
            "ui": ui,
            "path": path or str(ui_path),
            "exists": ui_path.exists(),
        }

    @app.put("/api/modules/{module_id}/ui")
    async def save_runtime_module_ui(module_id: str, req: RuntimeModuleUiSaveRequest) -> dict[str, object]:
        """Save one module-local UI descriptor without changing Python execution."""
        if services.controller.snapshot().get("is_running"):
            raise HTTPException(status_code=409, detail="Cannot modify runtime module UI while a run is active.")
        ui_path = services._module_ui_path(module_id)
        safe_id = ModuleConfigStore.safe_module_id(module_id)
        ui = services._normalize_module_ui_descriptor(req.ui if isinstance(req.ui, dict) else {}, owner=safe_id, strict=True)
        payload = {"ui": ui}
        ui_path.parent.mkdir(parents=True, exist_ok=True)
        ui_path.write_text(yaml.safe_dump(payload, sort_keys=False, allow_unicode=True), encoding="utf-8")
        manifest = next((item for item in services._runtime_agent_manifests_payload(PRIMARY_RUNTIME_GRAPH_ID, include_unattached=True)["agents"] if item.get("module_id") == safe_id or item.get("id") == safe_id), {})
        return {
            "ok": True,
            "module_id": safe_id,
            "ui": ui,
            "path": str(ui_path),
            "reason": req.reason,
            "author": req.author,
            "manifest": manifest,
        }

    @app.post("/api/modules/{module_id}/register-generated")
    async def register_generated_runtime_module(
        module_id: str, expected_module_digest: str | None = Body(default=None, embed=True),
    ) -> dict[str, object]:
        """Approve and activate a Module Designer-generated adapter after static validation."""
        with services._module_config_store().locked(editing=True):
            _require_module_revision(module_id, expected_module_digest)
            return _register_generated_runtime_module(module_id)

    def _register_generated_runtime_module(module_id: str) -> dict[str, object]:
        if services.controller.snapshot().get("is_running"):
            raise HTTPException(status_code=409, detail="Cannot register generated module while a run is active.")
        payload = ModuleConfigStore.normalize_payload(dict(services._module_config_payload(module_id)))
        module = payload.get("module", {}) if isinstance(payload, dict) else {}
        if not isinstance(module, dict):
            raise HTTPException(status_code=400, detail="Invalid module payload.")
        safe_id = ModuleConfigStore.safe_module_id(module_id)
        adapter_path = generated_adapter_path(services.RUNTIME_MODULE_ROOT, safe_id)
        source_digest, errors = review_generated_adapter(adapter_path)
        if errors:
            return {"ok": False, "module_id": safe_id, "registered": False, "errors": errors, "adapter_path": str(adapter_path)}
        metadata = module.setdefault("metadata", {})
        if not isinstance(metadata, dict):
            metadata = {}
            module["metadata"] = metadata
        module["handler"] = GENERATED_MODULE_HANDLER_ID
        for step in module.get("internal_graph", []) if isinstance(module.get("internal_graph"), list) else []:
            if isinstance(step, dict) and str(step.get("handler") or "").strip() == "runtime.step_complete":
                step.pop("handler", None)
        safety = module.setdefault("safety", {})
        if isinstance(safety, dict):
            safety["requires_human_approval"] = True
            safety["live_requires_validation"] = True
            safety["dry_run_supported"] = True
        metadata["pending_handler_registration"] = False
        metadata["generated_adapter_approved"] = True
        metadata["generated_adapter_sha256"] = source_digest
        metadata["generated_adapter_handler_id"] = GENERATED_MODULE_HANDLER_ID
        metadata["generated_adapter_registered_at"] = datetime.now(timezone.utc).isoformat()
        metadata["generated_adapter_path"] = str(adapter_path)
        normalized = {"module": module}
        enabled, enable_errors = generated_adapter_enabled(safe_id, normalized, services.RUNTIME_MODULE_ROOT)
        if not enabled:
            return {"ok": False, "module_id": safe_id, "registered": False, "errors": enable_errors, "adapter_path": str(adapter_path)}
        errors = services._validate_module_payload(safe_id, normalized)
        if errors:
            return {"ok": False, "module_id": safe_id, "registered": False, "errors": errors, "adapter_path": str(adapter_path)}
        dry_run = services._module_dry_run_evidence(safe_id, normalized)
        version = services._module_config_store().save_version(
            safe_id,
            normalized,
            reason="runtime_module_register_generated_adapter",
            author="runtime_ide",
        )
        services._module_config_store().write_active(safe_id, normalized)
        return {
            "ok": True,
            "module_id": safe_id,
            "registered": True,
            "handler": GENERATED_MODULE_HANDLER_ID,
            "adapter_path": str(adapter_path),
            "version": version,
            "dry_run": dry_run,
            "module": normalized,
        }

    @app.post("/api/modules/{module_id}/load")
    async def load_runtime_module_into_management(module_id: str) -> dict[str, object]:
        """Load a module into the standalone management workspace without changing runtime config."""
        payload, digest = _module_baseline(module_id)
        services._RUNTIME_MODULE_MANAGEMENT_LOADED.add(module_id)
        return {
            "ok": True,
            "module_id": module_id,
            "module_digest": digest,
            "loaded": True,
            "loaded_module_ids": sorted(services._RUNTIME_MODULE_MANAGEMENT_LOADED),
            "runtime_effect": _module_management_runtime_effect(),
            "lifecycle": services._module_management_lifecycle(module_id, payload),
            "module": payload,
        }

    @app.post("/api/modules/{module_id}/unload")
    async def unload_runtime_module_from_management(module_id: str) -> dict[str, object]:
        """Unload a module from the management workspace without deleting module.yaml."""
        payload = services._module_config_payload(module_id)
        services._RUNTIME_MODULE_MANAGEMENT_LOADED.discard(module_id)
        return {
            "ok": True,
            "module_id": module_id,
            "loaded": False,
            "loaded_module_ids": sorted(services._RUNTIME_MODULE_MANAGEMENT_LOADED),
            "runtime_effect": _module_management_runtime_effect(),
            "lifecycle": services._module_management_lifecycle(module_id, payload),
        }

    @app.get("/api/modules/{module_id}/versions")
    async def get_runtime_module_versions(module_id: str) -> dict[str, object]:
        """List saved versions for one module config."""
        services._module_config_payload(module_id)
        return {"ok": True, "module_id": module_id, "versions": services._module_config_store().list_versions(module_id)}

    @app.get("/api/modules/{module_id}/versions/{version_id}")
    async def get_runtime_module_version(module_id: str, version_id: str) -> dict[str, object]:
        """Return one saved module config version without activating it."""
        services._module_config_payload(module_id)
        try:
            version = services._module_config_store().read_version(module_id, version_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, "module_id": module_id, "version": version}

    def _requested_module_payload(module_id: str, req: RuntimeModuleSaveRequest | None) -> dict:
        if req:
            _require_module_revision(module_id, req.expected_module_digest)
        if not req or not req.owner_plan_only:
            return dict(req.module) if req and req.module else services._module_config_payload(module_id)
        proposed = req.module.get("module")
        if (module_id not in {"knowledge", "guardian"} or not isinstance(proposed, dict)
                or proposed.get("id") != module_id):
            raise HTTPException(status_code=400, detail="Expected a matching Knowledge or Guardian plan.")
        active = copy.deepcopy(services._module_config_payload(module_id))
        if "owner_plan" in proposed:
            active["module"]["owner_plan"] = proposed["owner_plan"]
        else:
            active["module"].pop("owner_plan", None)
        return active

    @app.post("/api/modules/{module_id}/validate")
    async def validate_runtime_module(module_id: str, req: RuntimeModuleSaveRequest | None = None) -> dict[str, object]:
        """Validate an active or draft module config without writing it."""
        payload = _requested_module_payload(module_id, req)
        errors = services._validate_module_payload(module_id, payload)
        return {"ok": not errors, "module_id": module_id, "errors": errors}

    @app.post("/api/modules/{module_id}/dry-run")
    async def dry_run_runtime_module(module_id: str, req: RuntimeModuleSaveRequest | None = None) -> dict[str, object]:
        """Validate and enumerate structural paths without calling owner functions."""
        payload = _requested_module_payload(module_id, req)
        errors = services._validate_module_payload(module_id, payload)
        if errors:
            return {
                "ok": False, "module_id": module_id, "errors": errors,
                "mode": "structural_preview", "executes_owner_functions": False,
                "graph_revision": "", "paths": [], "sequence": [], "summary": _module_dry_run_summary([]),
            }
        return {**services._module_dry_run_evidence(module_id, payload), "errors": []}

    @app.put("/api/modules/{module_id}")
    async def save_runtime_module(module_id: str, req: RuntimeModuleSaveRequest) -> dict[str, object]:
        """Validate, version, and optionally activate one module config."""
        store = services._module_config_store()
        with store.locked(editing=True):
            return _save_runtime_module(store, module_id, req)

    def _save_runtime_module(store: ModuleConfigStore, module_id: str, req: RuntimeModuleSaveRequest) -> dict:
        if services.controller.snapshot().get("is_running"):
            raise HTTPException(status_code=409, detail="Cannot modify runtime module while a run is active.")
        if not req.module:
            raise HTTPException(status_code=400, detail="Missing module payload.")
        payload = ModuleConfigStore.normalize_payload(_requested_module_payload(module_id, req))
        errors = services._validate_module_payload(module_id, payload)
        if errors:
            return {
                "ok": False,
                "module_id": module_id,
                "errors": errors,
                "version": None,
                "dry_run": {"ok": False, "module_id": module_id, "sequence": [], "summary": _module_dry_run_summary([])},
            }
        dry_run = services._module_dry_run_evidence(module_id, payload)
        version = store.save_version(module_id, payload, reason=req.reason, author=req.author)
        if req.activate:
            store.write_active(module_id, payload)
        return {
            "module_digest": services._module_file_digest(module_id) if req.activate else None,
            **({"applied_module": payload} if req.activate and req.owner_plan_only else {}),
            "ok": True,
            "module_id": module_id,
            "errors": [],
            "version": version,
            "activated": req.activate,
            "dry_run": dry_run,
        }

    return get_runtime_module_ui, save_runtime_module_ui
