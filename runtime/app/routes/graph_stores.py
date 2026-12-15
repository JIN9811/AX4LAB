"""Graph stores: AX4LAB web interface."""

from __future__ import annotations

from pathlib import Path
from fastapi import HTTPException
from graphs import GraphConfig, GraphVersionStore, ModuleConfigStore, load_graph_config
from graphs import review_catalog
from app.runtime_requests import PRIMARY_RUNTIME_GRAPH_ID
from app import experiment_library


def bind_graph_stores(services):
    def _graph_config_items() -> list[tuple[str, Path, GraphConfig]]:
        return review_catalog.config_items(services.RUNTIME_GRAPH_CONFIG_ROOT, PRIMARY_RUNTIME_GRAPH_ID)

    def _graph_config_path(graph_id: str) -> Path:
        """Resolve one graph id to its config file."""
        if experiment_library.saved(graph_id):
            experiment_library.read(graph_id)
            return experiment_library.file_for(graph_id)
        for item_id, path, _config in _graph_config_items():
            if item_id == graph_id:
                return path
        raise HTTPException(status_code=404, detail=f"Unknown graph_id={graph_id}")

    def _graph_config_runtime_path(path: Path) -> str:
        """Return a stable graph config path for runtime handoff payloads."""
        try:
            return path.resolve().relative_to(services.RUNTIME_PATHS.repository_root).as_posix()
        except ValueError:
            return str(path)

    def _load_runtime_graph_config(graph_id: str) -> GraphConfig:
        """Load one runtime graph config by graph id."""
        return load_graph_config(_graph_config_path(graph_id))

    def _graph_version_store(graph_id: str = PRIMARY_RUNTIME_GRAPH_ID) -> GraphVersionStore:
        """Return the file-backed graph version store for one graph config."""
        return GraphVersionStore(
            active_config_path=_graph_config_path(graph_id),
            version_root=services.RUNTIME_GRAPH_VERSION_ROOT,
        )

    def _module_config_store() -> ModuleConfigStore:
        """Return the file-backed module config store."""
        return ModuleConfigStore(
            module_root=services.RUNTIME_MODULE_ROOT,
            version_root=services.RUNTIME_MODULE_VERSION_ROOT,
        )

    return (
        _graph_config_items,
        _graph_config_path,
        _graph_config_runtime_path,
        _load_runtime_graph_config,
        _graph_version_store,
        _module_config_store,
    )
