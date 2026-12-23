"""Read the Runtime IDE catalog and build its non-actuating compilation registry."""
from pathlib import Path

import yaml
from graphs.generated_adapter import GENERATED_MODULE_HANDLER_ID, generated_adapter_enabled
from graphs.registry import HandlerRegistry
from graphs.schema import GraphConfig, load_graph_config, load_module_config
from utils.runtime_paths import _resolve_reference


def config_items(root: Path, primary: str) -> list[tuple[str, Path, GraphConfig]]:
    """Return all discoverable graph configs, with the main closed-loop graph first."""
    items: list[tuple[str, Path, GraphConfig]] = []
    for path in sorted(root.glob("*.yaml")):
        try:
            config = load_graph_config(path)
        except Exception:
            continue
        items.append((config.id, path, config))
    return sorted(items, key=lambda item: (item[0] != primary, item[0]))


def review_handlers(agent_names) -> HandlerRegistry:
    """Build the Runtime IDE handler allowlist from registered runtime agents."""
    registry = HandlerRegistry()

    async def _noop(runtime_state: dict[str, object], *, node_id=None) -> dict[str, object]:
        return runtime_state

    for handler_id in {"runtime.dispatch", "runtime.idle", "runtime.terminal", "runtime.step_complete", GENERATED_MODULE_HANDLER_ID}:
        registry.register(handler_id, _noop)
    for agent_name in agent_names:
        registry.register(f"agent.{agent_name}", _noop)
    return registry


def installed_module(root: Path, ref: str, *, loader=load_module_config) -> dict:
    """Resolve only a declared id in its own canonical, unlinked directory."""
    module_id = ref.removeprefix("modules/")
    if not module_id or "/" in module_id:
        return {}
    try:
        path = _resolve_reference(f"{root.name}/{module_id}/module.yaml", root.parent)
        if path != root.parent.resolve() / root.name / module_id / "module.yaml":
            return {}
        module = loader(path).model_dump(mode="json", exclude_none=True, by_alias=True)
    except (OSError, ValueError, yaml.YAMLError):
        return {}
    return module if module.get("id", module_id) == module_id else {}


def module_snapshot(root: Path, graph: GraphConfig | None = None, *, loader=load_module_config) -> dict[str, dict]:
    """Read each installed declaration once. Installation alone grants no execution rights."""
    root = Path(root)
    refs = (dict.fromkeys(n.module_id for n in graph.nodes if n.module_id) if graph is not None
            else (f"modules/{p.parent.name}" for p in root.glob("*/module.yaml")))
    modules = {}
    for ref in refs:
        if module := installed_module(root, ref, loader=loader):
            modules[ref.removeprefix("modules/")] = module
    return modules


def module_ids(root: Path) -> set[str]:
    """Return installed ids, excluding broken or mismatched catalog entries."""
    return set(module_snapshot(root))


def generated_stage_errors(node, module: dict, root: Path) -> list[str]:
    """A generated dispatch must bind a registered source, never a catalog placeholder."""
    module_id = (node.module_id or "").removeprefix("modules/")
    if not node.stage or not module_id or module.get("id") != module_id:
        return ["missing or mismatched generated stage module"]
    if module.get("enabled", True) is not True or module.get("status", "active") != "active":
        return ["generated module is not active"]
    if module.get("execution_graph") is not None:
        return ["generated adapters cannot replace a migrated execution_graph owner"]
    # Existing agent nodes can be overridden by a registered adapter; independent
    # generated nodes must additionally obtain a per-execution human decision.
    override = node.kind == "agent" and node.handler.startswith("agent.") and node.stage == module_id
    if node.handler != GENERATED_MODULE_HANDLER_ID and not override:
        return ["generated module requires its own generated stage handler"]
    if not override and module.get("safety", {}).get("requires_human_approval") is not True:
        return ["generated stage requires human approval"]
    try:
        return generated_adapter_enabled(module_id, {"module": module}, root)[1]
    except ValueError as exc:
        return [str(exc)]
