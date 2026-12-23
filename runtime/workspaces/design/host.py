"""Lazy public host binding. Installation neither starts compute nor touches devices."""
import threading

from .api import create_router


def install_design_workspace(app, paths, templates, *, select_sea_proposal=None):
    from app.settings_lab import register_design

    lock = threading.Lock()
    instance = None

    def service():
        nonlocal instance
        with lock:
            if instance is None:
                from .service import DesignService
                from .print_checks import LocalPrintChecker
                checker = LocalPrintChecker(paths) if hasattr(paths, 'runtime_root') else None
                instance = DesignService(paths.memory_root, paths.artifact_root, print_checker=checker)
            return instance

    def shutdown():
        with lock:
            if instance is not None:
                instance.shutdown()

    app.state.design_workspace = service
    app.include_router(create_router(service, templates, select_sea_proposal=select_sea_proposal))
    register_design(app, service)
    app.router.add_event_handler('shutdown', shutdown)
