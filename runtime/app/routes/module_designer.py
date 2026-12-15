"""Module designer: AX4LAB web interface."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any
from fastapi import HTTPException
from backends.endpoint_routes import inference_routes
from graphs import ModuleConfig, ModuleConfigStore
from app.runtime_requests import RuntimeModuleCreateRequest
from app.routes.graph_catalog import _extract_json_object


def _module_designer_system_prompt() -> str:
    """Return the fixed system prompt used by the Module Designer model."""
    return (
        "You are the AX4LAB Runtime IDE Module Designer. Convert one uploaded Python module "
        "into an AX4LAB internal module adapter. Return only strict JSON. "
        "The generated file must respect the AX4LAB communication contract: async run(state: "
        "OrchestratorState, ctx: AgentContext) -> AgentResult, no top-level side effects, no "
        "hardware/network action during import, structured errors, and all tool/device work routed "
        "through ctx.tools or existing allowlisted handlers. Classify the module category. "
        "Do not invent unregistered handler ids; if execution needs new Python registration, keep "
        "handler as runtime.step_complete and explain pending_handler_registration in notes."
    )


def _module_designer_user_prompt(
    *,
    req: RuntimeModuleCreateRequest,
    safe_id: str,
    source_excerpt: str,
    source_truncated: bool,
    handler_names: list[str],
    tool_names: list[str],
) -> str:
    """Build the bounded prompt for Python-to-AX4LAB module conversion."""
    return json.dumps(
        {
            "task": "convert_python_file_to_atr_internal_module",
            "module_id": safe_id,
            "requested_label": req.label,
            "requested_category": req.category,
            "requested_handler": req.handler,
            "requested_llm_role": req.llm_role,
            "operator_notes": req.notes,
            "source_filename": req.source_filename,
            "source_truncated_for_prompt": source_truncated,
            "atr_protocol_contract": {
                "adapter_signature": "async run(state: OrchestratorState, ctx: AgentContext) -> AgentResult",
                "return_type": "agents.base_agent.AgentResult",
                "state_type": "orchestrator.state.OrchestratorState",
                "tool_access": "ctx.tools.call(tool_name, payload)",
                "no_import_side_effects": True,
                "output_rule": "AgentResult.data must be JSON-serializable and merge-safe",
            },
            "allowed_handlers": handler_names[:64],
            "registered_tools": tool_names[:160],
            "required_json_schema": {
                "label": "short operator label",
                "category": "one of orchestration/design/fabrication/vision/manipulation/equipment/analysis/optimization/knowledge/guardian/runtime/custom or a concise custom slug",
                "handler": "one allowed handler id, usually runtime.step_complete unless an existing agent handler is appropriate",
                "llm_role": "optional task route hint",
                "tools": ["registered tool names only"],
                "internal_graph": [{"id": "01_step", "label": "Step label", "kind": "internal_step", "handler": "optional allowed handler"}],
                "notes": "operator-facing transformation summary",
                "transformed_source": "complete Python source for the AX4LAB adapter file",
            },
            "uploaded_python_source": source_excerpt,
        },
        ensure_ascii=False,
    )


def _module_id_from_graph_node_module_id(module_id: str | None) -> str:
    """Normalize a graph node module reference such as modules/design to design."""
    if not module_id:
        return ""
    return Path(str(module_id).strip()).name


def bind_module_designer(services):
    async def _transform_module_source_with_model(req: RuntimeModuleCreateRequest, safe_id: str) -> dict[str, Any]:
        """Use the active inference backend to transform uploaded Python into AX4LAB module JSON."""
        source_text = str(req.source_text or "")
        if not source_text.strip():
            raise HTTPException(status_code=400, detail="Module Designer requires a Python source file.")

        source_limit = 7200
        source_excerpt = source_text[:source_limit]
        source_truncated = len(source_text) > source_limit
        handlers = sorted(services._runtime_graph_handler_registry().names())
        tools = sorted(services._registered_tool_names())
        ctx = services.controller._deps.agent_context
        requested_model = str(req.transform_model or "").strip() or os.getenv(
            "AUTONOMOUS_MODULE_DESIGNER_MODEL",
            "",
        ).strip()
        attempts = inference_routes(ctx, "module_designer", llm={"model": requested_model})
        model = attempts[0].reference
        last_error: Exception | None = None
        response = None
        used_model = model
        for _backend_name, backend, attempt_model, role in attempts:
            prepare_model = getattr(backend, "prepare_model", None)
            if prepare_model is not None:
                await prepare_model(attempt_model)
            try:
                response = await backend.complete(
                    model=attempt_model,
                    system_prompt=_module_designer_system_prompt(),
                    user_prompt=_module_designer_user_prompt(
                        req=req,
                        safe_id=safe_id,
                        source_excerpt=source_excerpt,
                        source_truncated=source_truncated,
                        handler_names=handlers,
                        tool_names=tools,
                    ),
                    metadata={"task_type": "module_designer", "role": role, "max_tokens": 1400},
                )
                if not str(response.text or "").strip():
                    raise RuntimeError(f"empty LLM response from backend={_backend_name} model={attempt_model}")
                used_model = attempt_model
                break
            except Exception as exc:
                last_error = exc
        if response is None:
            raise HTTPException(status_code=502, detail=f"Module Designer model transform failed: {last_error}") from last_error

        try:
            payload = _extract_json_object(response.text)
        except Exception as exc:
            snippet = response.text[:1200] if response.text else ""
            raise HTTPException(status_code=502, detail=f"Module Designer model returned invalid module JSON: {exc}; response={snippet}") from exc

        transformed_source = str(payload.get("transformed_source") or "").strip()
        if not transformed_source:
            raise HTTPException(status_code=502, detail="Module Designer model response did not include transformed_source.")
        payload["_used_model"] = used_model
        payload["_model"] = response.model
        payload["_source_truncated_for_prompt"] = source_truncated
        return payload

    def _module_runtime_summary(module_id: str) -> dict[str, object]:
        """Return the editable module runtime metadata exposed by dry-run APIs."""
        if not module_id:
            return {}
        try:
            payload = services._module_config_payload(module_id)
        except HTTPException:
            return {"module_id": module_id, "missing": True}
        normalized = ModuleConfigStore.normalize_payload(dict(payload))
        module = normalized.get("module", {}) if isinstance(normalized, dict) else {}
        if not isinstance(module, dict):
            return {"module_id": module_id, "missing": True}
        try:
            module = ModuleConfig.model_validate(module).model_dump(mode="json", exclude_none=True, by_alias=True)
        except Exception as exc:
            return {"module_id": module_id, "schema_error": str(exc)}
        sequence = services._module_dry_run_sequence(module_id, {"module": module})
        pre_execution = [item for item in sequence if item.get("phase") == "pre_execution"]
        internal_graph = [item for item in sequence if item.get("phase") == "internal_graph"]
        return {
            "module_id": module.get("id", module_id),
            "label": module.get("label", ""),
            "handler": module.get("handler", ""),
            "effective_handler": module.get("handler", ""),
            "llm_role": module.get("llm_role", ""),
            "tool_count": len(module.get("tools", [])) if isinstance(module.get("tools"), list) else 0,
            "pre_execution_count": len(pre_execution),
            "internal_graph_count": len(internal_graph),
            "sequence": sequence,
            "runtime_contract": module.get("runtime_contract", {}) if isinstance(module.get("runtime_contract"), dict) else {},
            "device_bridge_contracts": module.get("device_bridge_contracts", []) if isinstance(module.get("device_bridge_contracts"), list) else [],
            "output_contracts": module.get("output_contracts", []) if isinstance(module.get("output_contracts"), list) else [],
            "io_contract": module.get("io_contract", {}) if isinstance(module.get("io_contract"), dict) else {},
            "safety": module.get("safety", {}) if isinstance(module.get("safety"), dict) else {},
        }

    def _validate_module_payload(module_id: str, payload: dict[str, Any]) -> list[str]:
        """Validate editable module config without executing Python source."""
        errors: list[str] = []
        normalized = ModuleConfigStore.normalize_payload(dict(payload))
        module = normalized.get("module", {}) if isinstance(normalized, dict) else {}
        if not isinstance(module, dict):
            return ["module payload must contain an object"]
        try:
            ModuleConfig.model_validate(module)
        except Exception as exc:
            errors.append(f"module schema validation failed: {exc}")
        if module.get("id") != module_id:
            errors.append(f"module_id path/body mismatch: {module_id} != {module.get('id')}")
        if module.get("owner_plan") is not None:
            installed = services._installed_agent_module(module_id)
            owner = (
                services.controller._deps.agent_registry.get_installed(installed.agent_name)
                if installed is not None else None
            )
            validate_declaration = getattr(owner, "validate_plan_declaration", None)
            if not callable(validate_declaration):
                errors.append(f"owner_plan is unsupported for module: {module_id}")
            else:
                try:
                    validate_declaration(copy.deepcopy(module["owner_plan"]), services.controller._state)
                except (TypeError, ValueError) as exc:
                    errors.append(f"owner_plan validation failed: {exc}")
        execution_graph = module.get("execution_graph")
        installed_owner = services.controller._deps.agent_registry.get_module(module_id)
        catalog = services._module_execution_catalog(module_id)
        if catalog is not None and execution_graph is None:
            errors.append(f"execution_graph is required for migrated module: {module_id}")
        elif execution_graph is not None:
            if catalog is None:
                errors.append(f"execution_graph is unsupported for module: {module_id}")
            elif isinstance(execution_graph, dict):
                try:
                    from agents.execution_graph import compile_execution_graph

                    compile_execution_graph(execution_graph, catalog)
                except Exception as exc:
                    errors.append(f"execution_graph validation failed: {exc}")
            else:
                errors.append("execution_graph must be an object")
        handler_registry = services._runtime_graph_handler_registry().names()
        handler = str(module.get("handler", ""))
        if handler not in handler_registry:
            errors.append(f"unregistered handler: {handler}")
        migrated_handler = (
            f"agent.{installed_owner.agent_name}" if installed_owner is not None
            else f"agent.{services.controller._deps.orchestrator_agent_name}" if module_id == "orchestrator" else None
        )
        if execution_graph is not None and migrated_handler is not None and handler != migrated_handler:
            errors.append(f"handler must remain {migrated_handler} while execution_graph is configured")
        llm_role = module.get("llm_role", "")
        if llm_role is not None and not isinstance(llm_role, str):
            errors.append("llm_role must be a string")
        llm = module.get("llm", {})
        if llm and not isinstance(llm, dict):
            errors.append("llm must be an object")
        elif isinstance(llm, dict):
            for key in ("backend", "model", "primary", "fallback"):
                if key in llm and not isinstance(llm[key], str):
                    errors.append(f"llm.{key} must be a string")
            for key in ("temperature", "top_p"):
                if key in llm and not isinstance(llm[key], int | float):
                    errors.append(f"llm.{key} must be numeric")
            if "max_tokens" in llm and (not isinstance(llm["max_tokens"], int) or int(llm["max_tokens"]) < 1):
                errors.append("llm.max_tokens must be a positive integer")
        timeout = module.get("timeout_s")
        if timeout is not None and (not isinstance(timeout, int | float) or float(timeout) < 0):
            errors.append("timeout_s must be a non-negative number")
        retry = module.get("retry", {})
        if retry and not isinstance(retry, dict):
            errors.append("retry must be an object")
        elif isinstance(retry, dict):
            max_attempts = retry.get("max_attempts")
            if max_attempts is not None and (not isinstance(max_attempts, int) or not 0 <= max_attempts <= 10):
                errors.append("retry.max_attempts must be an integer between 0 and 10")
            backoff_s = retry.get("backoff_s")
            if backoff_s is not None and (not isinstance(backoff_s, int | float) or float(backoff_s) < 0):
                errors.append("retry.backoff_s must be a non-negative number")
        prompt = module.get("prompt", {})
        if prompt and not isinstance(prompt, (dict, str)):
            errors.append("prompt must be an object or string")
        elif isinstance(prompt, dict):
            for key in ("path", "system", "developer", "user_template"):
                if key in prompt and not isinstance(prompt[key], str):
                    errors.append(f"prompt.{key} must be a string")
        pre_execution = module.get("pre_execution", [])
        if pre_execution and not isinstance(pre_execution, list):
            errors.append("pre_execution must be a list")
        elif isinstance(pre_execution, list):
            pre_ids = [str(step.get("id", "")) for step in pre_execution if isinstance(step, dict)]
            for index, step in enumerate(pre_execution, start=1):
                if not isinstance(step, dict):
                    errors.append(f"pre_execution contains non-object step at {index}")
                    continue
                if not str(step.get("id", "")).strip():
                    errors.append(f"pre_execution step at {index} must have id")
                handler_id = str(step.get("handler") or "").strip()
                if not handler_id:
                    errors.append(f"pre_execution step at {index} must have handler")
                elif handler_id not in handler_registry:
                    errors.append(f"unregistered pre_execution handler at {index}: {handler_id}")
                if "enabled" in step and not isinstance(step["enabled"], bool):
                    errors.append(f"pre_execution.enabled at {index} must be boolean")
                for key in ("output_key", "event_type", "label", "kind"):
                    if key in step and not isinstance(step[key], str):
                        errors.append(f"pre_execution.{key} at {index} must be a string")
            for step_id in sorted({step_id for step_id in pre_ids if step_id and pre_ids.count(step_id) > 1}):
                errors.append(f"duplicate pre_execution step id: {step_id}")
        internal_graph = module.get("internal_graph", [])
        if not isinstance(internal_graph, list):
            errors.append("internal_graph must be a list")
        else:
            if isinstance(module.get("execution_graph"), dict) and internal_graph:
                errors.append("internal_graph must be empty when execution_graph is configured")
            step_ids = [str(step.get("id", "")) for step in internal_graph if isinstance(step, dict)]
            missing_id_count = sum(1 for step_id in step_ids if not step_id.strip())
            if missing_id_count:
                errors.append(f"internal_graph contains {missing_id_count} step(s) without id")
            malformed_step_count = sum(1 for step in internal_graph if not isinstance(step, dict))
            if malformed_step_count:
                errors.append(f"internal_graph contains {malformed_step_count} non-object step(s)")
            duplicates = sorted({step_id for step_id in step_ids if step_id and step_ids.count(step_id) > 1})
            for step_id in duplicates:
                errors.append(f"duplicate internal_graph step id: {step_id}")
            for index, step in enumerate(internal_graph, start=1):
                if not isinstance(step, dict):
                    continue
                step_handler = step.get("handler")
                if step_handler and str(step_handler) not in handler_registry:
                    errors.append(f"unregistered internal_graph step handler at {index}: {step_handler}")
        safety = module.get("safety", {})
        if safety and not isinstance(safety, dict):
            errors.append("safety must be an object")
        elif isinstance(safety, dict):
            for key in ("live_requires_validation", "dry_run_supported", "requires_human_approval"):
                if key in safety and not isinstance(safety[key], bool):
                    errors.append(f"safety.{key} must be boolean")
        registered_tools: set[str] = set()
        try:
            registered_tools = set(services.controller._deps.agent_context.tools.list_tools())
        except Exception:
            registered_tools = set()
        tools = module.get("tools", [])
        if tools and not isinstance(tools, list):
            errors.append("tools must be a list")
        elif isinstance(tools, list):
            for index, tool in enumerate(tools, start=1):
                if not isinstance(tool, str) or not tool.strip():
                    errors.append(f"tools[{index}] must be a non-empty string")
                    continue
                if registered_tools and tool.strip() not in registered_tools:
                    errors.append(f"unregistered tool: {tool.strip()}")
        return errors

    return (
        _transform_module_source_with_model,
        _module_runtime_summary,
        _validate_module_payload,
    )
