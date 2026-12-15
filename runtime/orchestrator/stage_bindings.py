"""Resolve graph configuration, stage contexts and runtime owners."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any, Mapping
import yaml
from agents.base_agent import AgentContext
from agents.harness.projection import current_task_event_payload, task_event_type
from utils.runtime_paths import current_paths, _resolve_reference
from graphs import GraphConfig, load_graph_config
from orchestrator.state import Stage
from orchestrator.module_context import ModuleRuntimeContext


class StageBindings:
    @staticmethod
    def _load_config(graph_config_path: str | Path | None) -> GraphConfig:
        """Load the configured executable graph."""
        if graph_config_path is None:
            graph_config_path = current_paths().runtime_root / "graphs/configs/atr_closed_loop.yaml"
        return load_graph_config(graph_config_path)

    @staticmethod
    def _resolve_module_root(module_root: str | Path | None) -> Path:
        """Return the graph root containing module paths such as modules/design."""
        if module_root is None:
            return current_paths().runtime_root / "graphs"
        return Path(module_root).resolve()

    def _load_module_configs(self) -> dict[str, dict[str, Any]]:
        """Load editable module configs referenced by graph nodes."""
        configs: dict[str, dict[str, Any]] = {}
        for node in self._graph_config.nodes:
            if not node.stage or not node.module_id:
                continue
            try:
                module_path = _resolve_reference(f"{node.module_id}/module.yaml", self._module_root)
            except ValueError:
                continue
            if not module_path.exists():
                continue
            raw = yaml.safe_load(module_path.read_text(encoding="utf-8")) or {}
            module = raw.get("module", raw) if isinstance(raw, dict) else {}
            if isinstance(module, dict):
                configs[node.stage] = module
        return configs

    def _load_owner_module_configs(self) -> dict[str, dict[str, Any]]:
        """Pin ordinary and sidecar owner modules for every call in this loop."""
        configs: dict[str, dict[str, Any]] = {}
        for node in self._graph_config.nodes:
            if not node.module_id:
                continue
            try:
                module_path = _resolve_reference(f"{node.module_id}/module.yaml", self._module_root)
            except ValueError:
                continue
            if not module_path.is_file():
                continue
            raw = yaml.safe_load(module_path.read_text(encoding="utf-8")) or {}
            module = raw.get("module", raw) if isinstance(raw, dict) else {}
            if not isinstance(module, dict):
                continue
            handler = str(module.get("handler") or node.handler or "").strip()
            if handler.startswith("agent."):
                configs.setdefault(handler.removeprefix("agent."), deepcopy(module))
        return configs

    def _stage_configs_from_module_snapshots(
        self,
        modules: Mapping[str, Mapping[str, Any]],
    ) -> dict[str, dict[str, Any]]:
        """Project controller-pinned module identities onto ordinary graph stages."""
        by_module_id = {
            str(module.get("id") or ""): module
            for module in modules.values()
            if isinstance(module, Mapping) and str(module.get("id") or "")
        }
        by_module_id.update({str(module_id): module for module_id, module in modules.items()})
        configs: dict[str, dict[str, Any]] = {}
        for node in self._graph_config.nodes:
            if not node.stage or not node.module_id:
                continue
            module = by_module_id.get(node.module_id) or by_module_id.get(Path(node.module_id).name)
            if isinstance(module, Mapping):
                configs[node.stage] = deepcopy(dict(module))
        return configs

    @staticmethod
    def _owner_configs_from_module_snapshots(
        modules: Mapping[str, Mapping[str, Any]],
    ) -> dict[str, dict[str, Any]]:
        """Index pinned modules by their own executable handler, not pre-step caller."""
        owners: dict[str, dict[str, Any]] = {}
        for module in modules.values():
            handler = str(module.get("handler") or "").strip()
            if handler.startswith("agent."):
                owners.setdefault(handler.removeprefix("agent."), deepcopy(dict(module)))
        return owners

    def _graph_node_for_stage(self, stage: Stage):
        """Return the graph node bound to one stage, if present."""
        for node in self._graph_config.nodes:
            if node.stage == stage.value:
                return node
        return None

    def _handler_for_stage(self, stage: Stage) -> str:
        """Resolve the executable handler id strictly from module/graph config."""
        module = self._module_config_for_stage(stage)
        module_handler = str(module.get("handler") or "").strip() if module else ""
        if module_handler:
            return module_handler
        node = self._graph_node_for_stage(stage)
        return str(node.handler).strip() if node and node.handler else ""

    def _agent_name_for_stage(self, stage: Stage) -> str | None:
        """Resolve actual agent registry name from the configured handler id."""
        handler = self._handler_for_stage(stage)
        if handler.startswith("agent."):
            return handler.removeprefix("agent.")
        return None

    def _module_config_for_stage(self, stage: Stage) -> dict[str, Any]:
        """Return one stage module config, if configured."""
        return dict(self._module_configs.get(stage.value, {}))

    def _context_for_stage(
        self,
        stage: Stage,
        active_internal_step: dict[str, Any] | None = None,
        *, invoked_agent: str | None = None,
    ) -> AgentContext | ModuleRuntimeContext:
        """Return a stage-scoped context that applies module config hints."""
        from agents.module_discovery import bound_owner
        module = self._module_config_for_stage(stage)
        if not module or not isinstance(self._ctx, AgentContext):
            return self._ctx
        return ModuleRuntimeContext(
            self._ctx,
            module,
            stage,
            active_internal_step=active_internal_step,
            bound_owner=bound_owner(self._agent_registry, invoked_agent if active_internal_step is not None
                                    else self._agent_name_for_stage(stage)),
            state=self._state,
            is_current_state=lambda s: self._state is s and (not self._is_current_state or self._is_current_state(s)),
            current_module=lambda: self._module_configs.get(stage.value),
            gate_recorder=self._record_guardian_gate_snapshot,
            tool_call_recorder=self._record_tool_call_snapshot,
            decision_context_factory=self._context_for_stage,
            execution_event_emitter=self._emit_execution_event,
        )

    def _context_for_owner(self, agent_name: str, stage: Stage) -> AgentContext | ModuleRuntimeContext:
        """Apply a pinned module to supervisors that do not own an ordinary Stage."""
        from agents.module_discovery import bound_owner
        module = self._owner_module_configs.get(agent_name)
        if not module or not isinstance(self._ctx, AgentContext):
            return self._ctx
        return ModuleRuntimeContext(
            self._ctx,
            module,
            stage,
            state=self._state,
            is_current_state=lambda s: self._state is s and (not self._is_current_state or self._is_current_state(s)),
            current_module=lambda: self._owner_module_configs.get(agent_name),
            bound_owner=bound_owner(self._agent_registry, agent_name),
            gate_recorder=self._record_guardian_gate_snapshot,
            tool_call_recorder=self._record_tool_call_snapshot,
            decision_context_factory=self._context_for_stage,
            execution_event_emitter=self._emit_execution_event,
        )

    async def _emit_execution_event(self, event: dict[str, Any]) -> None:
        """Publish internal execution through the existing run event bus."""
        payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
        kind = task_event_type(event)
        if kind:
            # The graph bus logs/archives before controller dispatch. A retired
            # loop must drop its task events here, even if its old state matches.
            if self._is_current_state is not None and not self._is_current_state(self._state):
                return
            payload = current_task_event_payload(event, self._state.run_id)
            if payload is None:
                return
        event_type = kind or str(event.get("type") or "execution.trace")
        status = str(payload.get("status") or "")
        await self._emit(
            event_type=event_type,
            message=f"{payload.get('module_id', 'module')} {payload.get('node_id', 'graph')}: {status}",
            payload=deepcopy(payload),
            level="ERROR" if status == "failed" else "WARNING" if status == "cancelled" else "INFO",
        )

    def _module_runtime_payload(self, stage: Stage) -> dict[str, Any]:
        """Return sanitized module config details for events/state metadata."""
        module = self._module_config_for_stage(stage)
        if not module:
            return {}
        prompt = module.get("prompt") if isinstance(module.get("prompt"), dict) else {}
        metadata = module.get("metadata") if isinstance(module.get("metadata"), dict) else {}
        internal_steps = []
        if isinstance(module.get("internal_graph"), list):
            for index, step in enumerate(module["internal_graph"], start=1):
                if not isinstance(step, dict):
                    continue
                handler_configured = bool(str(step.get("handler") or "").strip())
                internal_steps.append(
                    {
                        "index": index,
                        "id": str(step.get("id") or f"step_{index}"),
                        "label": str(step.get("label") or step.get("id") or f"Step {index}"),
                        "kind": str(step.get("kind") or "internal_step"),
                        "handler": str(step.get("handler") or module.get("handler") or ""),
                        "handler_configured": handler_configured,
                    }
                )
        pre_steps = []
        if isinstance(module.get("pre_execution"), list):
            for index, step in enumerate(module["pre_execution"], start=1):
                if not isinstance(step, dict):
                    continue
                pre_steps.append(
                    {
                        "index": index,
                        "id": str(step.get("id") or f"pre_step_{index}"),
                        "label": str(step.get("label") or step.get("id") or f"Pre Step {index}"),
                        "kind": str(step.get("kind") or "pre_stage"),
                        "handler": str(step.get("handler") or ""),
                        "output_key": str(step.get("output_key") or step.get("id") or f"pre_step_{index}"),
                        "event_type": str(step.get("event_type") or "module_pre_step_completed"),
                        "enabled": bool(step.get("enabled", True)),
                    }
                )
        return {
            "module_id": module.get("id", stage.value),
            "label": module.get("label", ""),
            "handler": module.get("handler", ""),
            "effective_handler": self._handler_for_stage(stage),
            "llm_role": module.get("llm_role", ""),
            "llm": module.get("llm", {}) if isinstance(module.get("llm"), dict) else {},
            "prompt": {
                "path": prompt.get("path", ""),
                "system_override": bool(prompt.get("system")),
                "developer_override": bool(prompt.get("developer")),
            },
            "generated_adapter": {
                "handler_id": metadata.get("generated_adapter_handler_id", ""),
                "approved": bool(metadata.get("generated_adapter_approved", False)),
                "pending_registration": bool(metadata.get("pending_handler_registration", False)),
                "path": metadata.get("generated_adapter_path") or metadata.get("transformed_python_source_path") or metadata.get("transformed_source_path") or "",
            },
            "tools": module.get("tools", []) if isinstance(module.get("tools"), list) else [],
            "timeout_s": module.get("timeout_s"),
            "retry": module.get("retry", {}) if isinstance(module.get("retry"), dict) else {},
            "safety": module.get("safety", {}) if isinstance(module.get("safety"), dict) else {},
            "execution_graph_migrated": isinstance(module.get("execution_graph"), dict),
            "internal_graph": internal_steps,
            "pre_execution": pre_steps,
        }
