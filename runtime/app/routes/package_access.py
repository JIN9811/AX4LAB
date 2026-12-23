"""Package access: AX4LAB web interface."""

from __future__ import annotations

from graphs import ATRLangGraphCompiler, GraphConfig
from graphs import review_catalog


def bind_package_access(services):
    def _runtime_module_ids() -> set[str]:
        return review_catalog.module_ids(services.RUNTIME_MODULE_ROOT)

    def _runtime_graph_compiler(config: GraphConfig) -> ATRLangGraphCompiler:
        """Build a compiler with current handler and module allowlists."""
        root = services.RUNTIME_MODULE_ROOT
        return ATRLangGraphCompiler(config, services._runtime_graph_handler_registry(),
                                    modules=review_catalog.module_snapshot(root, config), modules_root=root)

    def _package_service():
        """Inject installed metadata and existing validation; never load device settings."""
        from device_bridges.module_discovery import discover_bridge_modules
        from packages.service import PackageService, installed_agent_packages

        def validate_graph(payload):
            config = GraphConfig.model_validate(payload)
            compiler = _runtime_graph_compiler(config)
            errors = compiler.validate()
            if not errors:
                compiler.compile()
            return errors

        return PackageService(
            agent_packages=installed_agent_packages(
                module.describe() for module in services.controller._deps.agent_registry.modules()),
            bridge_modules=[module.describe() for module in discover_bridge_modules()],
            installed_handlers=services._runtime_graph_handler_registry().names(),
            installed_module_ids=_runtime_module_ids(),
            validate_graph=validate_graph, validate_module=services._validate_module_payload,
        )

    return (
        _runtime_graph_compiler,
        _package_service,
    )
