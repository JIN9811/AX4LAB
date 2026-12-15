"""Endpoint installation must not construct another controller or device."""
import asyncio
import ast
from pathlib import Path

from fastapi import FastAPI


def test_mounted_services_and_ide_endpoints(handoff_no_external):
    from app import main

    schema = main.app.openapi()["paths"]
    ui = "/api/modules/{module_id}/ui"
    assert {"get", "put"} <= schema[ui].keys()
    assert {r.endpoint for r in main.app.routes if getattr(r, "path", None) == ui} == {
        main.get_runtime_module_ui, main.save_runtime_module_ui,
    }
    assert main.RuntimeModuleUiSaveRequest.__name__ in main.app.openapi()["components"]["schemas"]
    # Late-bound access is intentional. Check *all* such dependencies, including
    # uncommon recovery routes that cannot be invoked in a disconnected test.
    for source in (Path(main.__file__).parent / "routes").glob("*.py"):
        for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "services":
                assert hasattr(main, node.attr), (source.name, node.lineno, node.attr)


def test_optimized_routes_bind_late_and_keep_http_contract():
    from app.lerobot_routes import install_lerobot_routes

    app = FastAPI()
    calls = []
    class Stub:
        def policies_list(self, payload):
            calls.append(payload)
            return {"status": "ok"}
    install_lerobot_routes(app, bridge=Stub, publish=None, call_tool=None)
    assert not calls
    schema = app.openapi()["paths"]
    assert "post" in schema["/api/lerobot/isaac-lab/domain-mimic/run"]
    assert "post" in schema["/api/lerobot/isaac-lab/mimic-rgbd/render-missing"]
    endpoint = next(route.endpoint for route in app.routes if route.path == "/api/lerobot/policies")
    assert asyncio.run(endpoint()) == {"status": "ok"}
    assert calls == [{"mode": "test"}]


def test_display_projection_keeps_selected_fields_only():
    from app.planning_display import PlanningDisplay
    from app.controller import MainController

    data = {"name": "live", "hidden": "not for the display"}
    for view in (MainController, PlanningDisplay):
        assert view._select_runtime_fields(data, ("name",)) == {"name": "live"}
        assert view._select_runtime_fields(None, ("name",)) == {}


def test_agent_views_bind_to_the_supplied_runtime_only():
    from types import SimpleNamespace
    from app.routes.agent_views import install_agent_views

    def mount(stage):
        app = FastAPI()
        services = SimpleNamespace(
            controller=SimpleNamespace(snapshot=lambda: {"state": {"stage": stage}, "is_running": True}),
            _runtime_agent_manifests_payload=lambda: {"agents": [
                {"id": "DSN", "stage": "design", "label": "Design", "module_id": "design"}
            ]},
        )
        install_agent_views(app, services)
        return next(route.endpoint for route in app.routes if route.path == "/api/agents")

    first, second = mount("design"), mount("vision")
    assert asyncio.run(first())["agents"][0]["status"] == "running"
    assert asyncio.run(second())["agents"][0]["status"] == "idle"


def test_planning_geometry_without_a_controller():
    from app.control.geometry import PlanningGeometry

    box = PlanningGeometry._box_stl("test", [1, 2, 3])
    assert box.startswith("solid test")
    assert box.count("facet normal") == 12


def test_graph_event_projection_and_gate_policy_without_a_run():
    from orchestrator.runtime_payload import compact_runtime_payload
    from policies.guardian_risk import _decision_for_risk

    cycle = {}
    cycle["self"] = cycle
    assert compact_runtime_payload(cycle) == {"self": {"_omitted": "recursive_ref", "type": "dict"}}
    assert _decision_for_risk(0, alarms=[{"reason_code": "OPERATOR_STOP_REQUESTED"}],
                              stage="design", phase="action") == "safe_stop"
