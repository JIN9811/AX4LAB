"""Discover code-installed modules, never imports described by editable YAML."""
from importlib import import_module
from functools import cache
from types import MappingProxyType
from pathlib import Path

from agents.module_contract import AgentModule


def discover_agent_modules() -> tuple[AgentModule, ...]:
    modules = []
    identities = set()
    owners = set()
    for path in sorted(Path(__file__).parent.glob("*/module.py")):
        if not path.parent.name.isidentifier():
            continue
        declaration = getattr(import_module(f"agents.{path.parent.name}.module"), "MODULE", None)
        if not isinstance(declaration, AgentModule):
            raise ValueError(f"Installed module must export AgentModule MODULE: {path.parent.name}")
        if declaration.module_id in identities or declaration.agent_name in owners:
            raise ValueError(f"Duplicate installed module identity: {declaration.module_id}")
        identities.add(declaration.module_id)
        owners.add(declaration.agent_name)
        modules.append(declaration)
    return tuple(modules)


@cache
def installed_contracts():
    """Resolve trusted Python declarations once, independent of applied YAML."""
    from agents.core.orchestrator.owner import CONTRACT
    from agents.core.knowledge.module import CORE_MODULE as knowledge
    from agents.core.guardian.module import CORE_MODULE as guardian

    owners = {"orchestrator": CONTRACT}
    for module in (guardian, knowledge, *discover_agent_modules()):
        if module.module_id in owners:
            raise ValueError(f"Reserved owner identity: {module.module_id}")
        if module.owner is not None:
            owners[module.module_id] = module.owner
    return MappingProxyType(owners)


def bound_owner(registry, agent_name):
    """An editable parent ID is not an agent's installed identity."""
    lookup = getattr(registry, "module_for_agent", None)
    module = lookup(agent_name) if callable(lookup) and agent_name else None
    return getattr(module, "module_id", None)
