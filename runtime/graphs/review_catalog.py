"""Read the Runtime IDE catalog and build its non-actuating compilation registry."""
from pathlib import Path

import yaml
from graphs.generated_adapter import GENERATED_MODULE_HANDLER_ID
from graphs.registry import HandlerRegistry
from graphs.schema import GraphConfig, load_graph_config
from utils.yaml_cache import read_yaml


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

    async def _noop(runtime_state: dict[str, object]) -> dict[str, object]:
        return runtime_state

    for handler_id in {"runtime.dispatch", "runtime.idle", "runtime.terminal", "runtime.step_complete", GENERATED_MODULE_HANDLER_ID}:
        registry.register(handler_id, _noop)
    for agent_name in agent_names:
        registry.register(f"agent.{agent_name}", _noop)
    return registry


def module_ids(root: Path) -> set[str]:
    """Return module ids available to graph/module validation."""
    ids: set[str] = set()
    for path in root.glob("*/module.yaml"):
        try:
            raw = read_yaml(path) or {}
        except (OSError, yaml.YAMLError):
            ids.add(path.parent.name)
            continue
        module = raw.get("module", raw) if isinstance(raw, dict) else {}
        if isinstance(module, dict):
            ids.add(str(module.get("id") or path.parent.name))
        else:
            ids.add(path.parent.name)
    return ids
