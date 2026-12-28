"""Pages: AX4LAB web interface."""

from __future__ import annotations

import json
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from app import live_canvas
from app.routes.tutorials import install_tutorials
from utils.equipment_profiles import EquipmentProfileStore
from utils.equipment_skill_runtime import SkillContractError
from app.routes.skill_teaching import _skill_contract_http_error


async def _canvas_body(request: Request):
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise HTTPException(415, "Expected a JSON layout")
    raw = bytearray()
    async for part in request.stream():
        if len(raw) + len(part) > 65536:
            raise HTTPException(413, "Canvas exceeds 64 KiB")
        raw.extend(part)
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise HTTPException(422, "Invalid JSON layout") from exc
    if not isinstance(data, dict):
        raise HTTPException(422, "Expected a layout object")
    return data


def install_pages(app: FastAPI, services):
    install_tutorials(app, services)

    @app.get("/printer", response_class=HTMLResponse)
    async def printer_gui(request: Request) -> HTMLResponse:
        """Serve the selected 3DP profile and bridge control GUI."""
        return services.templates.TemplateResponse(
            request=request,
            name="printer.html",
            context={"title": "3D Printer GUI"},
        )

    @app.get("/bo", response_class=HTMLResponse)
    async def bo_gui(request: Request) -> HTMLResponse:
        """Serve Bayesian Optimization / MBO workspace GUI."""
        return services.templates.TemplateResponse(
            request=request,
            name="bo.html",
            context={"title": "BO Workspace"},
        )

    @app.get("/knowledge", response_class=HTMLResponse)
    async def knowledge_gui(request: Request) -> HTMLResponse:
        """Serve the Knowledge Graph, ontology, memory, and sync workspace."""
        return services.templates.TemplateResponse(
            request=request,
            name="knowledge.html",
            context={"title": "Knowledge Workspace"},
        )

    @app.get("/device-bridge/vision-utm", response_class=HTMLResponse)
    async def vision_utm_device_bridge_gui(request: Request) -> HTMLResponse:
        """Serve Camera/UTM Vision device bridge setup and verification GUI."""
        return services.templates.TemplateResponse(
            request=request,
            name="vision_utm_device_bridge.html",
            context={"title": "Vision Camera Device Bridge"},
        )

    def _canvas_request(body=None, *, save=False):
        catalog = live_canvas.catalog_for(services.RUNTIME_MODULE_ROOT.parent)
        root = services.controller._paths.memory_root
        try:
            if body is None:
                return live_canvas.read_profiles(root, catalog)
            return live_canvas.edit(root, catalog, body, save=save)
        except live_canvas.Conflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except (OSError, RecursionError, TypeError, json.JSONDecodeError) as exc:
            raise HTTPException(503, "Canvas storage unavailable") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get("/api/live-canvas")
    def get_live_canvas():
        return _canvas_request()

    @app.post("/api/live-canvas/validate")
    def validate_live_canvas(body: dict = Depends(_canvas_body)):
        return _canvas_request(body)

    @app.put("/api/live-canvas")
    def save_live_canvas(body: dict = Depends(_canvas_body)):
        return _canvas_request(body, save=True)

    @app.get("/ide/live-canvas", response_class=HTMLResponse)
    async def live_canvas_manager(request: Request) -> HTMLResponse:
        return services.templates.TemplateResponse(request=request, name="live_canvas.html", context={})

    @app.get("/ide", response_class=HTMLResponse)
    async def runtime_ide(request: Request) -> HTMLResponse:
        """Serve config-driven LangGraph Runtime IDE."""
        return services.templates.TemplateResponse(
            request=request,
            name="runtime_ide.html",
            context={"title": "AX4LAB Runtime IDE"},
        )

    @app.get("/module-management", response_class=HTMLResponse)
    async def module_management_tool(request: Request) -> HTMLResponse:
        """Serve the standalone Module Management Tool GUI."""
        return services.templates.TemplateResponse(
            request=request,
            name="module_management.html",
            context={"title": "Module Management Tool"},
        )

    @app.get("/planning", response_class=HTMLResponse)
    async def planning(request: Request) -> HTMLResponse:
        """Serve the live-mode GUI workspace (legacy planning route)."""
        return await live_gui(request)

    @app.get("/live", response_class=HTMLResponse)
    async def live_gui(request: Request) -> HTMLResponse:
        """Serve the live-mode GUI conversation workspace."""
        from workspaces.design.agent_inputs import resolve_agent_inputs
        from workspaces.design.profile_reference import FIELDS, planning_draft, profile_reference
        selection = {key: request.query_params[key] for key in FIELDS if key in request.query_params}
        if selection:
            try:
                selection["design_profile_revision"] = int(selection.get("design_profile_revision", ""))
                selection = profile_reference(selection)
                resolve_agent_inputs(selection, memory_root=services.controller._paths.memory_root, require_saved_final=True)
            except (ValueError, TypeError) as exc:
                raise HTTPException(409, "Saved Design Workspace revision unavailable. Reopen the profile.") from exc
        return services.templates.TemplateResponse(
            request=request,
            name="planning.html",
            context={"title": "Live GUI", "virtual_review_enabled": services.DISCONNECTED_LAB_ENABLED, "virtual_review_run": services._current_run_id(),
                     "workspace_selection": selection,
                     "workspace_draft": planning_draft(selection) if selection else ""},
        )

    @app.get("/equipment/windows", response_class=HTMLResponse)
    async def windows_equipment_gui(request: Request) -> HTMLResponse:
        """Serve Windows PyAutoGUI bridge discovery and setup GUI."""
        return services.templates.TemplateResponse(
            request=request,
            name="windows_equipment.html",
            context={"title": "Windows Equipment Bridge", "equipment_profile_id":
                     request.query_params.get("profile_id") or EquipmentProfileStore(services.RUNTIME_PATHS.memory_root).selected_id()},
        )

    @app.get("/equipment/agent-manager", response_class=HTMLResponse)
    async def equipment_agent_manager(request: Request) -> HTMLResponse:
        """Serve the sole Profile-bound Lab Equipment flow authoring surface."""
        return services.templates.TemplateResponse(
            request=request,
            name="equipment_agent_manager.html",
            context={"title": "Lab Equipment Agent Manager"},
        )

    @app.get('/equipment/teaching', response_class=HTMLResponse)
    async def equipment_teaching_gui(request: Request) -> HTMLResponse:
        return services.templates.TemplateResponse(request=request, name='equipment_teaching.html',
            context={'title': 'Expert Teaching · Progress Drafts'})

    @app.get("/equipment/skills/{skill_id}/{version}/workflow-editor", response_class=HTMLResponse)
    async def equipment_skill_workflow_editor(request: Request, skill_id: str, version: str) -> HTMLResponse:
        """Serve the exact-version sequential Equipment Skill editor."""
        try:
            package = services._equipment_skill_registry().get(skill_id, version)
        except SkillContractError as exc:
            raise _skill_contract_http_error(exc) from exc
        return services.templates.TemplateResponse(
            request=request,
            name="equipment_skill_workflow_editor.html",
            context={
                "title": f"Skill Workflow · {skill_id}@{version}",
                "skill_id": skill_id,
                "skill_version": version,
                "skill_lifecycle": str(package.get("manifest", {}).get("lifecycle") or "draft"),
            },
        )
