"""Endpoint installation must not construct another controller or device."""
import asyncio

from fastapi import FastAPI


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
