"""Read-only graph-linked owner contracts and narrow setup delegation."""
from __future__ import annotations

from copy import deepcopy
import inspect
import math
from pathlib import Path
import time

import yaml
from utils.runtime_paths import current_paths, _resolve_reference


def availability_view(report: dict, now: float) -> dict:
    """Return evidence freshness, without mutating or renewing owner evidence."""
    view = deepcopy(report) if isinstance(report, dict) else {}
    times = (view.get("observed_at"), view.get("expires_at"), now)
    valid_times = all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in times)
    evidence = view.get("evidence_refs")
    if (not valid_times or not times[0] <= now < times[1]
            or not isinstance(evidence, list) or not evidence or not all(isinstance(v, str) and v.strip() for v in evidence)
            or not view.get("owner") or not view.get("capability")
            or view.get("status") not in ("ready", "busy", "unavailable", "blocked", "unknown")):
        view["status"] = "unknown"
    return view


class OwnerCatalog:
    """Discover graph-linked owners only. Metadata is descriptive, never executable.

    Live catalogs re-read graph-linked YAML; snapshot() freezes graph bindings and
    module contracts for an execution run. Registry callbacks remain owner-owned.
    """

    def __init__(self, registry, graph_config, *, graph_root=None):
        self.registry = registry
        self.graph_config = graph_config
        self.graph_root = Path(graph_root if graph_root is not None else current_paths().runtime_root / "graphs").resolve()
        self._pinned_bindings = None
        self._stage_definitions = None
        self._setup_adapter = None

    def _module(self, node):
        if not node.module_id:
            return {}
        try:
            path = _resolve_reference(f"{node.module_id}/module.yaml", self.graph_root)
        except ValueError:
            return {}
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, yaml.YAMLError):
            return {}
        module = raw.get("module", raw) if isinstance(raw, dict) else {}
        return module if isinstance(module, dict) else {}

    def _bindings(self):
        if self._pinned_bindings is not None:
            return deepcopy(self._pinned_bindings)
        return self.resolve_with_modules()[0]

    def resolve_with_modules(self, *, module_configs=None):
        """Read a fresh set of bindings and their source declarations in one pass."""
        if self._pinned_bindings is not None:
            raise ValueError("A pinned run cannot resolve new module declarations")
        # Multiple graph nodes may reference one module (e.g. Vision entry and
        # verification). Read it once per resolution, never across resolutions.
        module_values, modules = {}, {}
        for node in self.graph_config.nodes:
            if node.module_id not in module_values:
                module_values[node.module_id] = (self._module(node) if module_configs is None
                    else module_configs.get((node.module_id or "").removeprefix("modules/"), {}))
            modules[node.id] = module_values[node.module_id]
        contracts = {}
        for node in self.graph_config.nodes:
            module = modules[node.id]
            contracts[str(module.get("handler") or "").strip() or str(node.handler or "").strip()] = module.get("orchestration_contract")
        rows = []

        def append(node, handler, role, contract, step_id=None):
            handler = handler.strip() if isinstance(handler, str) else handler
            if not isinstance(handler, str) or not handler.startswith("agent."):
                return
            valid = (isinstance(contract, dict) and isinstance(contract.get("version"), str)
                     and bool(contract["version"]) and all(isinstance(contract.get(k), dict) for k in ("admission", "result", "acceptance")))
            rows.append({"node_id": node.id, "step_id": step_id, "module_id": node.module_id,
                         "stage": node.stage, "handler": handler, "owner": handler.removeprefix("agent."),
                         "role": role, "executable": role != "overlay",
                         "contract": deepcopy(contract) if valid else {},
                         "contract_version": contract["version"] if valid else None,
                         "contract_status": "known" if valid else "unknown"})

        dispatch = set(self.graph_config.stage_dispatch.values())
        for node in self.graph_config.nodes:
            module = modules[node.id]
            handler = str(module.get("handler") or "").strip() or str(node.handler or "").strip()
            append(node, handler, "stage_dispatch" if node.id in dispatch else "overlay", module.get("orchestration_contract"))
            if node.id in dispatch:
                steps = module.get("pre_execution", [])
                for step in steps if isinstance(steps, list) else []:
                    if isinstance(step, dict) and step.get("enabled", True):
                        handler = str(step.get("handler") or "").strip()
                        append(node, handler, "pre_execution", contracts.get(handler), step.get("id"))
        return rows, modules

    def snapshot(self, *, module_configs=None):
        frozen = OwnerCatalog(self.registry, deepcopy(self.graph_config), graph_root=self.graph_root)
        if self._pinned_bindings is not None and module_configs is None:
            frozen._pinned_bindings = deepcopy(self._pinned_bindings)
            frozen._stage_definitions = deepcopy(self._stage_definitions)
        else:
            from orchestrator.route_projection import stage_definitions
            rows, modules = self.resolve_with_modules(module_configs=module_configs)
            frozen._pinned_bindings = deepcopy(rows)
            frozen._stage_definitions = stage_definitions(self.graph_config, modules)
        return frozen

    def plan_inputs(self, state, *, start=None):
        """Share graph dispatch and module outputs with every plan projection."""
        if self._stage_definitions is None:
            return self.snapshot().plan_inputs(state, start=start)
        from orchestrator.route_projection import remaining_visits
        route = remaining_visits(state, self.graph_config, self._stage_definitions, start=start)
        return {"graph_id": self.graph_config.id, "route_override": route}

    def bindings(self):
        """Share the same owner membership with execution and presentation."""
        return deepcopy(self._bindings())

    def extend_setup(self, adapter):
        """Compose setup support on this catalog only, never on the registered agent."""
        self._setup_adapter = adapter
        return self

    def _owner(self, owner):
        if owner not in {row["owner"] for row in self._bindings()}:
            raise ValueError(f"Owner is not active in graph: {owner}")
        try:
            return self.registry.get(owner)
        except KeyError as exc:
            raise ValueError(f"Owner is not registered: {owner}") from exc

    def registered(self, owner):
        try:
            self._owner(owner)
        except ValueError:
            return False
        return True

    def cached_availability(self, owner, capability, state):
        """Use only an existing scoped report; review must never probe a device."""
        reports = state.run_metadata.get("availability_reports", {})
        reports = reports.get(owner, {}) if isinstance(reports, dict) else {}
        report = reports.get(capability, {}) if isinstance(reports, dict) else {}
        return self._availability(owner, capability, state, report)

    @staticmethod
    def _availability(owner, capability, state, report):
        if (not isinstance(report, dict) or report.get("owner") != owner
                or report.get("capability") != capability or report.get("run_id") != state.run_id):
            return {"owner": owner, "capability": capability, "status": "unknown"}
        return availability_view(report, time.time())

    def describe(self, state, ctx):
        rows = self._bindings()
        descriptors = {}
        for row in rows:
            owner = row["owner"]
            if owner not in descriptors:
                try:
                    descriptors[owner] = self._setup_owner(owner).setup_descriptor()
                except ValueError:
                    descriptors[owner] = {"write_enabled": False, "fields": []}
            row["setup"] = deepcopy(descriptors[owner])
            row["availability"] = {"owner": owner, "capability": "inspect", "status": "unknown"}
        return rows

    async def inspect(self, owner: str, capability: str, state, ctx) -> dict:
        unknown = {"owner": owner, "capability": capability, "status": "unknown"}
        try:
            agent = self._owner(owner)
        except ValueError:
            return unknown
        bindings = [row for row in self._bindings() if row["owner"] == owner]
        if not any(row["contract_status"] == "known" for row in bindings):
            return unknown
        callback = getattr(agent, "inspect_availability", None)
        if callable(callback):
            report = callback(capability, state, ctx)
            if inspect.isawaitable(report):
                report = await report
            return self._availability(owner, capability, state, report)
        return self.cached_availability(owner, capability, state)

    def _setup_owner(self, owner):
        agent = self._owner(owner)
        native = all(callable(getattr(agent, method, None)) for method in
                     ("setup_descriptor", "validate_setup", "apply_setup", "read_setup"))
        if self._setup_adapter is not None:
            agent = self._setup_adapter(owner, agent, native)
        elif not native:
            agent = None
        if agent is None:
            raise ValueError(f"Owner has no setup write support: {owner}")
        return agent

    def validate(self, owner: str, changes: dict, state) -> dict:
        return self._setup_owner(owner).validate_setup(deepcopy(changes), state)

    async def apply(self, owner: str, changes: dict, state, request_id: str) -> dict:
        result = self._setup_owner(owner).apply_setup(deepcopy(changes), state, request_id)
        return await result if inspect.isawaitable(result) else result

    def readback(self, owner: str, state) -> dict:
        return deepcopy(self._setup_owner(owner).read_setup(state))
