"""Create one runtime and mount the domain handlers in dispatch order."""

from __future__ import annotations

from experiments.disconnected_lab import verification_kit_enabled

import asyncio
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from urllib.parse import unquote

from typing import Any

from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from app.request_boundary import RequestBoundary
from fastapi.templating import Jinja2Templates
from backends.endpoint_routes import refresh_inference_routes

from device_bridges.lerobot.task_console import router as b601_console_router
from device_bridges.lerobot.manipulation_api import router as manipulation_bridge_router
from device_bridges.lerobot.task_workspace import router as manipulation_workspace_router
from agents.bo.agent import BOAgent
from agents.equipment.agent import LabEquipmentAgent
from app.planning_recovery import ResearchRecoveryConflict
from app.bootstrap import load_runtime
from knowledge.graph_backend import graph_backend_from_env
from knowledge.graphify_bridge import scan_project_graph
from knowledge.service import KnowledgeService
from knowledge.reconciliation_service import KnowledgeReconciliationService, KnowledgeReconciliationWorker
from device_bridges.lerobot_bridge import LeRobotBridge
from device_bridges.printer_fleet.monitoring import shared_video, close_monitors
from contextvars import ContextVar
from device_bridges.specimen_pose_tracker import SpecimenPoseTrackerBridge
from device_bridges.utm_runtime_bridge import UTMRuntimeProcessManager
from experiments.bo_visualization import rebuild_legacy_continuous_objective_trace
from objectives.compiler import ObjectiveCompileError
from objectives.service import ObjectiveConflict, ObjectiveNotFound, ObjectiveService
from utils.config_loader import load_all_configs
from utils.lerobot_rollout_profile import LEROBOT_ROLLOUT_PROFILE_PATH
from utils.monitor_process import monitor_process, close_monitor_processes
from utils.manipulation_profile import MANIPULATION_AGENT_PROFILE_PATH
from utils.equipment_profiles import equipment_profile_scope
from utils.equipment_skill_vision import SkillVisionEvidence
from utils.local_pyautogui_bridge import LocalPyAutoGUIBridgeSupervisor
from utils.paths import resolve_path
from utils.runtime_paths import resolve_runtime_path
from utils.printer_profile import PRINT_PROFILE_PATH, load_print_profile
from utils.plc_bridge_service import PLCBridgeService
from app.viewer_shutdown import ViewerStreamShutdown

from app.routes.plc_access import PLCConfigRequest, PLCVirtualInputRequest, bind_plc_access
from app.routes.objective_access import LIVE_AGENT_DEFINITIONS, LIVE_AGENT_REPORT_PROFILES
from app.routes.credentials import _read_workspace_settings, _write_workspace_settings, bind_credentials
from app.routes.bridge_access import bind_bridge_access
from app.routes.printer_profiles import (
    _detect_printer_reachable_host,
    _probe_bambu_http_artifact_fetch,
    _record_manual_printer,
    _redacted_selected_printer_connection,
    _reserve_manual_printer,
    _safe_bambu_http_filename,
    _selected_printer_autoejection_payload,
    _selected_printer_profile_live_gates,
    bind_printer_profiles,
)
from app.routes.robot_access import (
    _joint_telemetry_artifacts,
    _joint_telemetry_public_session,
    bind_robot_access,
)
from app.routes.camera_access import bind_camera_access
from app.routes.manual_access import bind_manual_access
from app.routes.dashboard import install_dashboard
from app.routes.plc import install_plc
from app.routes.pages import install_pages
from app.routes.windows_console import install_windows_console
from app.routes.resources import bind_resources
from app.routes.guardian_status import bind_guardian_status
from app.routes.runtime_state import install_runtime_state
from app.routes.utm_camera import install_utm_camera
from app.routes.agent_views import install_agent_views
from app.routes.operator_events import install_operator_events
from app.routes.graph_stores import bind_graph_stores
from app.routes.knowledge_stores import (
    _knowledge_reconciliation_worker,
    _knowledge_relation_summary,
    _manual_knowledge_context,
    bind_knowledge_stores,
)
from app.routes.ide_contract import bind_ide_contract
from app.routes.module_views import _agent_manifest_icon_path, _agent_manifest_short, bind_module_views
from app.routes.ui_descriptors import install_ui_descriptors
from app.routes.module_management import _module_management_runtime_effect, bind_module_management
from app.routes.bridge_descriptors import (
    _graph_config_digest,
    _normalized_bridge_manifests,
    bind_bridge_descriptors,
)
from app.routes.graph_catalog import (
    _extract_json_object,
    _graph_list_item,
    _module_category,
    _module_designer_category,
    _module_list_item,
    _normalize_designer_steps,
    _runtime_module_template_payload,
    _safe_source_filename,
    bind_graph_catalog,
)
from app.routes.module_designer import _module_id_from_graph_node_module_id, bind_module_designer
from app.routes.module_execution import _module_dry_run_summary, bind_module_execution
from app.routes.run_artifacts import bind_run_artifacts
from app.routes.agent_reports import _event_matches_agent, bind_agent_reports
from app.routes.device_state import bind_device_state
from app.routes.run_evidence import bind_run_evidence
from app.routes.package_access import bind_package_access
from app.routes.runtime_catalog import install_runtime_catalog
from app.routes.runtime_modules import install_runtime_modules
from app.routes.graph_editing import install_graph_editing
from app.routes.objectives import install_objectives
from app.routes.bo_settings import install_bo_settings
from app.routes.bo_runs import install_bo_runs
from app.routes.inference import install_inference
from app.routes.utm_checklist import (
    _physical_validation_identity_gate,
    _request_audit_log_gate,
    _windows_utm_evidence_audit_from_raw_result,
    _windows_utm_proof_checklist,
    bind_utm_checklist,
)
from app.routes.utm_validation import bind_utm_validation
from app.routes.utm_readiness import (
    _windows_bridge_request_log_from_bridge,
    _windows_utm_readiness_from_bridge,
    bind_utm_readiness,
)
from app.routes.utm_vision import _windows_utm_vision_frame_ids, bind_utm_vision
from app.routes.utm_proof import (
    _windows_proof_artifact_records,
    _windows_proof_csv_probe,
    _windows_proof_image_signature,
    bind_utm_proof,
)
from app.routes.utm_preflight import _windows_utm_live_preflight_from_bridge, install_utm_preflight
from app.routes.skill_jobs import (
    _EQUIPMENT_SKILL_AUTHORING_THREADS,
    _EQUIPMENT_SKILL_DEPLOYMENT_THREADS,
    _EquipmentSkillAuthoringStopped,
    _EquipmentSkillDeploymentStopped,
    _equipment_skill_success,
    bind_skill_jobs,
)
from app.routes.skill_teaching import (
    _complete_equipment_annotation_payload,
    _complete_equipment_json_with_retry,
    _equipment_skill_synthesis_evidence,
    _equipment_skill_synthesis_workflow,
    _skill_contract_http_error,
    install_skill_teaching,
)
from app.routes.skill_editor import install_skill_editor
from app.routes.skill_deployment import install_skill_deployment
from app.routes.equipment_flows import bind_equipment_flows
from app.routes.experiment_devices import bind_experiment_devices
from app.routes.equipment_profiles import _equipment_vision_link_request, install_equipment_profiles
from app.routes.equipment_checks import install_equipment_checks
from app.routes.printer_status import install_printer_status
from app.routes.lab_telemetry import install_lab_telemetry
from app.routes.printer_video import (
    _bambu_video_config,
    _local_monitor_client,
    _sanitize_bambu_video_payload,
    install_printer_video,
)
from app.routes.printer_fleet import install_printer_fleet
from app.routes.printer_start import (
    _bambu_autoejection_operator_checklist,
    _bambu_start_gate_blockers,
    install_printer_start,
)
from app.routes.printer_readiness import _bambu_native_gcode_consumer_readiness, install_printer_readiness
from app.routes.printer_slicing import install_printer_slicing
from app.routes.printer_settings import install_printer_settings
from app.routes.windows_bridge import install_windows_bridge
from app.routes.robot_monitor import install_robot_monitor
from app.routes.lerobot import (
    _manipulation_profile_from_request,
    _manipulation_spec_from_request,
    install_lerobot,
)
from app.routes.manipulation import install_manipulation
from app.routes.robot_datasets import install_robot_datasets
from app.routes.knowledge import install_knowledge
from app.routes.live_events import _package_runtime_event, install_live_events
from app.routes.live_planning import install_live_planning
from app.routes.run_control import install_run_control
from app.routes.run_recovery import install_run_recovery
from app.routes.run_records import install_run_records

# Inject this runtime explicitly; handlers resolve replaceable services at request time.
services = sys.modules[__name__]
controller = load_runtime()
RUNTIME_PATHS = controller._deps.paths
if RUNTIME_PATHS is None:
    raise RuntimeError("Bootstrap must supply finalized RuntimePaths")

app = FastAPI(title="AX4LAB")


_printer_request = ContextVar("printer_request", default=None)


@app.middleware("http")
async def printer_workspace_scope(request: Request, call_next):
    path = request.url.path
    targeted_read = request.method == "GET" and request.headers.get("x-printer-id")
    if ((request.method != "POST" and not targeted_read) or not path.startswith("/api/printer/")
            or path.startswith("/api/printer/fleet")):
        return await call_next(request)
    try:
        manager = _printer_bridge_manager()
        profile, _ = manager.fleet_selection()
        expected = request.headers.get("x-printer-id")
        if expected and profile.profile_id != expected:
            raise ValueError("Active printer changed. Reload before continuing.")
        if path in {"/api/printer/profile", "/api/printer/material-priority",
                    "/api/printer/autoejection-config", "/api/printer/connection"}:
            from device_bridges.printer_fleet.management import editable
            rev = request.headers.get("x-printer-revision")
            editable(manager, profile, int(rev) if rev else None)
    except (KeyError, ValueError) as exc:
        return JSONResponse({"detail": str(exc)}, status_code=409)
    token = _printer_request.set(manager)
    try:
        return await call_next(request)
    finally:
        _printer_request.reset(token)


@app.middleware("http")
async def equipment_workspace_profile_scope(request: Request, call_next):
    """All existing workspace actions use the profile viewed by this tab."""
    path = request.url.path
    if not (path.startswith("/api/equipment/") or path == "/equipment/windows" or path.startswith("/equipment/windows/")):
        return await call_next(request)
    requested = request.query_params.get("profile_id", "") or request.headers.get("x-equipment-profile", "")
    match = re.match(r"/api/equipment/profiles/([^/]+)(?:/|$)", path)
    path_profile = unquote(match.group(1)) if match else ""
    if path_profile and requested and path_profile != requested:
        return JSONResponse({"detail": "Conflicting equipment profile identities"}, status_code=422)
    profile_id = path_profile or requested
    if not profile_id:
        return await call_next(request)
    try:
        _equipment_profile_registry().get(profile_id)
    except ValueError as exc:
        return JSONResponse({"detail": str(exc)}, status_code=404)
    with equipment_profile_scope(profile_id):
        return await call_next(request)

app.add_middleware(ViewerStreamShutdown)
app.add_middleware(RequestBoundary)

app.state.specimen_pose_server_started_at_ms = int(time.time() * 1000)
templates = Jinja2Templates(directory=str(resolve_runtime_path("web/templates", paths=RUNTIME_PATHS)))
app.include_router(b601_console_router)
app.include_router(manipulation_bridge_router)
app.include_router(manipulation_workspace_router)
DISCONNECTED_LAB_ENABLED = verification_kit_enabled()
if DISCONNECTED_LAB_ENABLED:
    from app.disconnected_lab import make_router as disconnected_lab_router
    from app.offline_airless_api import make_router as offline_airless_router
    # This rehearsal uses synthetic measurements and a recording-only simulator.
    # It must not acquire a live transport or alter application-wide dependencies.
    app.include_router(disconnected_lab_router(lambda: controller, templates))
    app.include_router(offline_airless_router(lambda: controller))
app.mount("/static", StaticFiles(directory=str(resolve_runtime_path("web/static", paths=RUNTIME_PATHS))), name="static")
app.mount(
    "/assets/robotis-omx",
    StaticFiles(directory=str(resolve_runtime_path("sim/robotis_omx", paths=RUNTIME_PATHS))),
    name="robotis-omx-assets",
)

_LOCAL_PYAUTOGUI_BRIDGE_SUPERVISOR: LocalPyAutoGUIBridgeSupervisor | None = None
_KNOWLEDGE_RECONCILIATION_SERVICE: KnowledgeReconciliationService | None = None
_KNOWLEDGE_RECONCILIATION_WORKER: KnowledgeReconciliationWorker | None = None
_KNOWLEDGE_RECONCILIATION_KNOWLEDGE_SERVICE: KnowledgeService | None = None
_EQUIPMENT_AGENTIC_RUN_GUARD = threading.Lock()
_EQUIPMENT_AGENTIC_ACTIVE_PROFILES: set[str] = set()
_EQUIPMENT_CONSOLE_ACTIVE_PROFILES: dict[str, int] = {}
_EQUIPMENT_AGENTIC_CANCEL_EVENTS: dict[str, threading.Event] = {}
_EQUIPMENT_AGENTIC_QM_WORKERS: dict[str, str] = {}
_EQUIPMENT_AGENTIC_RESET_PROFILES: set[str] = set()
_BO_VISUALIZATION_UPGRADE_CACHE: dict[tuple[str, int, str], dict[str, Any]] = {}
_PLC_BRIDGE_SERVICE: PLCBridgeService | None = None


@app.get("/favicon.ico", include_in_schema=False)
@app.head("/favicon.ico", include_in_schema=False)
async def favicon() -> FileResponse:
    """Serve the AX4LAB GUI favicon for browser default icon requests."""
    return FileResponse(resolve_runtime_path("web/static/favicon.svg", paths=RUNTIME_PATHS), media_type="image/svg+xml")


def _installed_agent_module(module_id: str):
    registry = getattr(getattr(controller, "_deps", None), "agent_registry", None)
    lookup = getattr(registry, "get_module", None)
    installed = lookup(module_id) if callable(lookup) else None
    if installed is not None:
        return installed
    names = getattr(registry, "names", None)
    get_installed = getattr(registry, "get_installed", None)
    if not callable(names) or not callable(get_installed):
        return None
    for agent_name in names():
        owner = get_installed(agent_name)
        core_module = getattr(owner, "core_module", None)
        contract = core_module() if callable(core_module) else None
        if contract is not None and contract.module_id == module_id:
            return contract
    return None


@app.get("/module-assets/{module_id}/{asset_path:path}")
async def get_agent_module_asset(module_id: str, asset_path: str):
    installed = _installed_agent_module(module_id)
    if (installed is None or installed.frontend_root is None
            or installed.agent_name not in controller._deps.agent_registry.active_names()):
        raise HTTPException(status_code=404, detail="Inactive or unknown module asset")
    root = installed.frontend_root.resolve()
    path = (root / asset_path).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise HTTPException(status_code=404, detail="Unknown module asset")
    return FileResponse(path)

PLC_CONFIG_PATH = RUNTIME_PATHS.runtime_root / "configs/plc.yaml"
PLC_CONFIG_MEMORY_PATH = RUNTIME_PATHS.memory_root / "plc_bridge_config.json"
PLC_TRANSACTION_STATE_PATH = RUNTIME_PATHS.memory_root / "plc_bridge_state.json"
AGENT_BASELINE_DOC_PATH = RUNTIME_PATHS.system_root / "runtime/agent_program_baseline.md"
BO_WORKSPACE_SETTINGS_PATH = RUNTIME_PATHS.memory_root / "bo_workspace_settings.json"
EQUIPMENT_SKILL_ROOT = RUNTIME_PATHS.memory_root / "equipment_skills"
EQUIPMENT_SKILL_FLOW_PATH = RUNTIME_PATHS.runtime_root / "graphs/modules/equipment/equipment_skill_flows.json"
EQUIPMENT_SKILL_FLOW_RUNTIME_ROOT = RUNTIME_PATHS.memory_root / "equipment_runtime/equipment_skill_flow_latest"
EQUIPMENT_RUNTIME_ROOT = RUNTIME_PATHS.memory_root / "equipment_runtime"
EQUIPMENT_SKILL_AUTHORING_JOB_ROOT = RUNTIME_PATHS.memory_root / "equipment_runtime/skill_authoring_jobs"
EQUIPMENT_WORKSPACE_SETTINGS_PATH = RUNTIME_PATHS.memory_root / "equipment_workspace_settings.json"
KNOWLEDGE_MEMORY_ROOT = RUNTIME_PATHS.memory_root / "knowledge"
from app.runtime_requests import PRIMARY_RUNTIME_GRAPH_ID
RUNTIME_GRAPH_CONFIG_ROOT = RUNTIME_PATHS.runtime_root / "graphs/configs"
RUNTIME_GRAPH_CONFIG_PATH = RUNTIME_GRAPH_CONFIG_ROOT / f"{PRIMARY_RUNTIME_GRAPH_ID}.yaml"
RUNTIME_GRAPH_VERSION_ROOT = RUNTIME_PATHS.memory_root / "graph_versions"
RUNTIME_MODULE_ROOT = RUNTIME_PATHS.runtime_root / "graphs/modules"
RUNTIME_MODULE_VERSION_ROOT = RUNTIME_PATHS.memory_root / "module_versions"
API_KEY_SETTINGS_PATH = RUNTIME_PATHS.memory_root / "api_keys.json"
LLM_CONNECTIONS_PATH = RUNTIME_PATHS.memory_root / "llm_connections.json"
API_KEY_DEFAULT_BASE_URL = controller._deps.agent_context.primary_backends['openai']._base_url
_connection_service = None


def _llm_connection_busy() -> bool:
    ctx = controller._deps.agent_context
    lease = ctx.llm_lease.status() if ctx.llm_lease else {}
    return bool((controller._run_task and not controller._run_task.done())
                or controller._planning_handoff_active()
                or controller._planning_request_lock.locked()
                or lease.get('active') or lease.get('waiting'))


def _llm_connections():
    from app.llm_connections import LLMConnections
    global _connection_service
    if _connection_service is None:
        _connection_service = LLMConnections(controller._deps.agent_context, LLM_CONNECTIONS_PATH,
                                             busy=_llm_connection_busy)
        _connection_service.load()
    return _connection_service


WANDB_LOCAL_API_KEY_SETTINGS_PATH = RUNTIME_PATHS.memory_root / "wandb_local_api_key.json"
TEST_MODE_EXECUTION_PROFILES_PATH = RUNTIME_PATHS.memory_root / "test_mode_execution_profiles.json"
LEROBOT_ACTION_LOG_ROOT = RUNTIME_PATHS.run_root / "lerobot_action_logs"
ACTIVE_ROBOT_CAM_LATEST_RESULT_PATH = RUNTIME_PATHS.run_root / "active_robot_cam/latest_active_robot_cam_result.json"
BAMBU_HTTP_EXPORT_ROOT = RUNTIME_PATHS.artifact_root / "bambu_http_exports"
BAMBU_DIRECT_COOLDOWN_POLL_SEC = 5.0
BAMBU_DIRECT_COOLDOWN_MAX_WAIT_SEC = 1800.0
_BAMBU_DIRECT_COOLDOWN_POLL_SEC = BAMBU_DIRECT_COOLDOWN_POLL_SEC
_BAMBU_DIRECT_COOLDOWN_MAX_WAIT_SEC = BAMBU_DIRECT_COOLDOWN_MAX_WAIT_SEC
_RUNTIME_GRAPH_DRY_RUN_RECORDS: dict[str, dict[str, object]] = {}
_SYSTEM_RESOURCE_CACHE: dict[str, object] = {"updated_at_monotonic": 0.0, "payload": {}, "last_good_gpu": {}}
try:
    _NVIDIA_SMI_TIMEOUT_SEC = float(os.getenv("AUTONOMOUS_NVIDIA_SMI_TIMEOUT_SEC", "5.0") or 5.0)
except ValueError:
    _NVIDIA_SMI_TIMEOUT_SEC = 5.0
_RUNTIME_MODULE_MANAGEMENT_LOADED: set[str] = set()
_LEROBOT_BRIDGE: LeRobotBridge | None = None
_LEROBOT_CONFIG_MTIME_NS: int = -1
_utm_runtime_manager: UTMRuntimeProcessManager | None = None
_specimen_pose_tracker: SpecimenPoseTrackerBridge | None = None


(
    _plc_config,
    _plc_bridge_service,
    _plc_status,
    _plc_mutation_payload,
    _plc_lifecycle_failure,
    _gui_emergency_stop,
    _gui_emergency_recovery,
) = bind_plc_access(services)


@app.exception_handler(ResearchRecoveryConflict)
async def handle_research_recovery_conflict(request: Request, exc: ResearchRecoveryConflict) -> Response:
    return JSONResponse(status_code=409, content={"detail": str(exc)})


@app.exception_handler(RequestValidationError)
async def plc_request_validation_error(
    request: Request,
    exc: RequestValidationError,
) -> Response:
    """Preserve the PLC mutation contract while leaving other validation unchanged."""
    failure_codes = {
        "/api/plc/config": "PLC_CONFIG_VALIDATION_FAILED",
        "/api/plc/virtual/input": "PLC_VIRTUAL_INPUT_VALIDATION_FAILED",
    }
    failure_code = failure_codes.get(request.url.path) if request.method == "POST" else None
    if failure_code is None:
        return await request_validation_exception_handler(request, exc)
    return JSONResponse(
        status_code=422,
        content=_plc_mutation_payload(
            ok=False,
            failure_code=failure_code,
            message="Invalid PLC request payload.",
            step_trace=[{"step": "REQUEST_VALIDATION", "status": "failed"}],
        ),
    )


def _objective_service() -> ObjectiveService:
    """Return the ObjectiveService shared with the runtime ToolRegistry."""
    service = controller._deps.agent_context.tools.resource("objective.service")
    if not isinstance(service, ObjectiveService):
        raise HTTPException(status_code=503, detail="Objective Compiler service is unavailable")
    return service


def _objective_http_error(exc: Exception) -> HTTPException:
    """Map bounded objective failures without exposing local storage paths."""
    if isinstance(exc, ObjectiveNotFound):
        return HTTPException(status_code=404, detail=str(exc).strip("'"))
    if isinstance(exc, ObjectiveConflict):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, (ObjectiveCompileError, ValueError, TypeError)):
        return HTTPException(status_code=422, detail=str(exc))
    return HTTPException(status_code=500, detail="Objective Compiler operation failed")


(
    _read_openai_api_key_from_local_env,
    _read_api_key_settings,
    _write_api_key_settings,
    _selected_api_endpoint_has_key,
    _public_api_key_settings,
    _apply_runtime_api_key_settings,
    _read_wandb_local_api_key_settings,
    _write_wandb_local_api_key_settings,
    _public_wandb_local_api_key_settings,
) = bind_credentials(services)


from app.run_review_routes import review_router
from app.recorded_review import recorded_review_router
from mcp_tools.operation_server import install_operations
from agents.harness.native_gateway import local_inference

app.state.operation_endpoint = install_operations(app, lambda: controller, RUNTIME_PATHS.memory_root)
app.include_router(recorded_review_router(
    controller._deps.run_root, lambda: local_inference(controller._deps.agent_context),
    state=lambda: controller._state,
))
from utils.run_review import RunReviewRecorder

app.include_router(review_router(controller._deps.run_root, templates, paths=RUNTIME_PATHS,
                                 module_lookup=_installed_agent_module))
from app.live_fullscreen import router as live_fullscreen_router
app.include_router(live_fullscreen_router)
from app.chat_attachment_routes import LiveMessageRoute
from app.live_conversation import register as register_live_conversation
from app.experimental_planning import register as register_experimental_planning

live_messages = APIRouter(route_class=LiveMessageRoute)
from device_bridges.serial_communication.host import install_serial_workspace
existing_serial_owner = install_serial_workspace(app, RUNTIME_PATHS, templates)
controller._deps.agent_context.tools.register_resource("serial.existing_owner", existing_serial_owner)
controller._deps.agent_context.tools.register_resource("serial.equipment_owner", existing_serial_owner)
controller._deps.agent_context.tools.register_resource("serial.existing_owner", existing_serial_owner)
from app.sea_design_review import select_draft
from workspaces.design.host import install_design_workspace
install_design_workspace(app, RUNTIME_PATHS, templates,
                         select_sea_proposal=(lambda workspace, key: select_draft(controller, workspace, key)) if DISCONNECTED_LAB_ENABLED else None)
_RUN_REVIEW_RECORDER = None
_ARTIFACT_PRESERVATION_SERVICE = None


@app.on_event("startup")
async def start_artifact_preservation() -> None:
    global _ARTIFACT_PRESERVATION_SERVICE
    from utils.artifact_preservation import PreservationService
    from utils.agent_artifact_archive import set_preservation_sink
    try:
        _ARTIFACT_PRESERVATION_SERVICE = PreservationService(paths=RUNTIME_PATHS)
        set_preservation_sink(_ARTIFACT_PRESERVATION_SERVICE.offer)
        run = controller._deps.run_root / controller._state.run_id
        if (run / 'runtime/loops').is_dir():
            _ARTIFACT_PRESERVATION_SERVICE.offer(run)
    except Exception:
        set_preservation_sink(None)  # Optional derived export cannot block the server.


@app.on_event("shutdown")
async def stop_artifact_preservation() -> None:
    from utils.agent_artifact_archive import set_preservation_sink
    set_preservation_sink(None)
    if _ARTIFACT_PRESERVATION_SERVICE is not None:
        _ARTIFACT_PRESERVATION_SERVICE.close()


@app.on_event("startup")
async def start_read_only_run_review() -> None:
    global _RUN_REVIEW_RECORDER
    try:
        _RUN_REVIEW_RECORDER = RunReviewRecorder(controller._deps.run_root, controller._state.run_id, paths=RUNTIME_PATHS)
        _RUN_REVIEW_RECORDER.start()
        controller.review_event_sink = _RUN_REVIEW_RECORDER.offer
        from utils import run_review
        run_review.capture_sink = _RUN_REVIEW_RECORDER.offer
    except Exception:
        # Optional presentation infrastructure cannot prevent runtime startup.
        controller.review_event_sink = None


@app.on_event("shutdown")
async def stop_read_only_run_review() -> None:
    controller.review_event_sink = None
    from utils import run_review
    run_review.capture_sink = None
    if _RUN_REVIEW_RECORDER is not None:
        _RUN_REVIEW_RECORDER.stop()
        await asyncio.to_thread(_RUN_REVIEW_RECORDER.thread.join, 2.0)


@app.on_event("startup")
async def keep_startup_side_effect_free() -> None:
    """Keep GUI startup free of model prewarming while applying saved secrets."""
    plc_service = _plc_bridge_service()
    controller.set_terminal_error_notifier(plc_service.set_terminal_estop)
    controller.set_plc_safety_status_provider(plc_service.status)
    await plc_service.start()
    _cleanup_bambu_video_stream_processes(include_orphans=True)
    _llm_connections()
    settings = _read_api_key_settings(import_env=True)
    await _apply_runtime_api_key_settings(settings, emit_event=False)
    await refresh_inference_routes(controller._deps.agent_context)
    app.state.route_observer = asyncio.create_task(_observe_inference_routes())
    controller._deps.agent_context.on_knowledge_ingest = None
    await _source_ingestion_service().start()


async def _observe_inference_routes():
    while True:
        await asyncio.sleep(4)
        await refresh_inference_routes(controller._deps.agent_context)


@app.on_event("shutdown")
async def stop_route_observer():
    task = getattr(app.state, "route_observer", None)
    if task:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@app.on_event("startup")
async def start_native_engines() -> None:
    from agents.harness.native_engine import prewarm
    from agents.harness.native_session import executable
    from agents.harness.profiles import compile_profiles
    import logging

    binary = executable()
    if not binary or not getattr(controller._deps.agent_context.primary_backend, "native_session", None):
        return

    async def warm(archive):
        try:
            profiles = compile_profiles() if archive else None
            if not archive or profiles:
                await prewarm(binary, profiles)
        except Exception:
            logging.getLogger(__name__).exception("Native engine prewarm failed. Start on demand.")

    await asyncio.gather(warm(False), warm(True))


@app.on_event("shutdown")
async def stop_native_engines() -> None:
    from agents.harness.native_engine import shutdown
    await shutdown()


@app.on_event("startup")
async def start_cpu_compute_pool() -> None:
    from utils.compute_pool import configure_compute_pool
    configure_compute_pool(int(os.environ.get('ATR_CPU_WORKERS', '3')), paths=RUNTIME_PATHS)


@app.on_event("shutdown")
async def stop_cpu_compute_pool() -> None:
    from utils.compute_pool import close_compute_pool
    await asyncio.to_thread(close_compute_pool)


@app.get('/api/runtime/compute')
async def cpu_compute_status() -> dict[str, Any]:
    from utils.compute_pool import compute_status
    return compute_status()


@app.on_event("shutdown")
async def shutdown_lerobot_subprocesses() -> None:
    """Release LeRobot live subprocesses so cameras/serial ports are not left busy."""
    if _SOURCE_INGESTION_SERVICE is not None:
        await _SOURCE_INGESTION_SERVICE.shutdown()
    if _PLC_BRIDGE_SERVICE is not None:
        await _PLC_BRIDGE_SERVICE.shutdown()
    controller.set_terminal_error_notifier(None)
    controller.set_plc_safety_status_provider(None)
    if _ROBOT_MONITOR_PUBLISHER is not None:
        _ROBOT_MONITOR_PUBLISHER.cancel()
    await asyncio.to_thread(close_monitor_processes)
    await asyncio.to_thread(close_monitors)
    _cleanup_bambu_video_stream_processes(include_orphans=True)
    _lerobot_bridge().shutdown()
    _utm_runtime_bridge().shutdown()
    if _LOCAL_PYAUTOGUI_BRIDGE_SUPERVISOR is not None:
        _LOCAL_PYAUTOGUI_BRIDGE_SUPERVISOR.stop()
    if _KNOWLEDGE_RECONCILIATION_WORKER is not None:
        await _KNOWLEDGE_RECONCILIATION_WORKER.shutdown()
    if _KNOWLEDGE_RECONCILIATION_KNOWLEDGE_SERVICE is not None:
        _KNOWLEDGE_RECONCILIATION_KNOWLEDGE_SERVICE.close()


from app import experiment_library

app.include_router(experiment_library.router)


from app.research_decision import DecisionRequest
from app.runtime_requests import (
    StartRunRequest,
    PlanningMessageRequest,
    OperatorTeleopHandoffConfirmRequest,
    RuntimeModuleCreateRequest,
    RuntimeModuleUiSaveRequest,
    RuntimeModelRequest,
)
from app.objective_requests import BOAgentRequest
from app.printer_requests import PrinterBambuAutoejectionProofTemplateRequest, PrinterSpcReadinessRequest
from app.equipment_requests import (
    EquipmentPreflightRequest,
    EquipmentAgenticRunRequest,
    EquipmentProfileCreateRequest,
    EquipmentSkillFlowSaveRequest,
    EquipmentSkillAnnotationRequest,
    EquipmentSkillDeploymentRequest,
)
from app.lerobot_requests import (
    LeRobotAPIRequest,
    ManipulationAgentBridgeRequest,
    LeRobotDevicePortAPIRequest,
)


(
    _load_agent_baseline_markdown,
    _equipment_bridge,
    _equipment_bridge_for_profile,
    _local_pyautogui_bridge_supervisor,
) = bind_bridge_access(services)


(
    _printer_bridge_manager,
    _fleet_editor,
    _bambu_http_public_base_url,
    _safe_bambu_http_artifact_source,
    _safe_bambu_http_export_path,
    _bambu_bed_clear_publish_evidence,
    _selected_print_profile,
    _selected_printer_slicer_payload,
) = bind_printer_profiles(services)


(
    _registered_lerobot_bridge,
    _lerobot_bridge,
    _joint_telemetry_session_context,
    _manipulation_runtime_state,
    _manipulation_runtime_view,
    _publish_lerobot_result,
    _call_lerobot_backend_tool,
) = bind_robot_access(services)


(
    _utm_runtime_bridge,
    _specimen_pose_tracker_bridge,
) = bind_camera_access(services)


(
    _check_manual_entry,
    _manual_windows_run,
) = bind_manual_access(services)


confirm_operator_teleop_handoff = install_dashboard(app, services)


install_plc(app, services)


install_pages(app, services)


proxy_windows_equipment_bridge_ui = install_windows_console(app, services)


_system_resource_snapshot = bind_resources(services)


_guardian_status_payload = bind_guardian_status(services)


install_runtime_state(app, services)


get_utm_runtime_frame_stream = install_utm_camera(app, services)


install_agent_views(app, services)


install_operator_events(app, services)


(
    _graph_config_items,
    _graph_config_path,
    _graph_config_runtime_path,
    _load_runtime_graph_config,
    _graph_version_store,
    _module_config_store,
) = bind_graph_stores(services)


(
    _knowledge_store,
    _markdown_store,
    _knowledge_graph_backend,
    _knowledge_service,
    _manual_knowledge_service,
    _legacy_knowledge_reconciliation_worker,
    _knowledge_reconciliation_service,
) = bind_knowledge_stores(services)


(
    _graph_config_payload,
    _runtime_ide_contract_payload,
) = bind_ide_contract(services)


_module_ui_payload = bind_module_views(services)


(
    _normalize_module_ui_descriptor,
    _module_ui_path,
) = install_ui_descriptors(app, services)


(
    _module_management_lifecycle,
    _runtime_agent_manifests_payload,
) = bind_module_management(services)


(
    _save_runtime_bridge_action_descriptor,
    _runtime_bridge_registry_payload,
) = bind_bridge_descriptors(services)


(
    _graph_version_evidence,
    _record_graph_dry_run,
    _graph_dry_run_evidence,
    _graph_live_dry_run_gate,
    _module_config_payload,
    _registered_tool_names,
) = bind_graph_catalog(services)
controller._graph_review_lookup = _graph_live_dry_run_gate


(
    _transform_module_source_with_model,
    _module_runtime_summary,
    _validate_module_payload,
) = bind_module_designer(services)


(
    _module_execution_catalog,
    _compiled_module_execution_graph,
    _module_dry_run_sequence,
    _module_dry_run_evidence,
) = bind_module_execution(services)


(
    _safe_run_dir,
    _safe_run_artifact_path,
    _current_run_id,
    _artifact_run_dir,
    _artifact_items_for_run,
    _attach_bo_artifact_urls,
    _attach_lhs_artifact_urls,
    _parse_artifact_id,
) = bind_run_artifacts(services)


(
    _agent_definition,
    _events_for_agent,
    _agent_report_payload,
) = bind_agent_reports(services)


_device_state_payload = bind_device_state(services)


(
    _require_current_run,
    _attach_guardian_incident_note,
    _approval_events_for_run,
    _runtime_graph_handler_registry,
) = bind_run_evidence(services)


(
    _runtime_graph_compiler,
    _package_service,
) = bind_package_access(services)


from packages.api import make_packages_router

app.include_router(make_packages_router(_package_service))


(
    _emit_graph_validation_failed,
    _emit_graph_compiled,
    _graph_dry_run_sequence,
    _module_file_digest,
    _ide_revision,
    _require_ide_revision,
) = install_runtime_catalog(app, services)


get_runtime_module_ui, save_runtime_module_ui = install_runtime_modules(app, services)


run_runtime_graph = install_graph_editing(app, services)


install_objectives(app, services)


get_bo_config = install_bo_settings(app, services)


if DISCONNECTED_LAB_ENABLED and importlib.util.find_spec("app.sea_research_decision") is not None:
    @app.post("/api/runs/{run_id}/research/decision")
    async def research_decision(run_id: str, req: DecisionRequest, request: Request):
        from app.sea_research_decision import propose
        try:
            return await propose(controller, request.app.state.design_workspace, run_id, req)
        except (ValueError, KeyError, OSError, RuntimeError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc


install_bo_runs(app, services)


post_runtime_model_load = install_inference(app, services)


_windows_utm_intermediate_file_evidence_gate = bind_utm_checklist(services)


(
    _windows_utm_runtime_metadata_from_live_validation_report,
    _windows_utm_evidence_audit_from_metadata,
) = bind_utm_validation(services)


(
    _windows_utm_proof_package_from_metadata,
    _persist_windows_utm_proof_package,
) = bind_utm_readiness(services)


(
    _windows_utm_vision_proof_draft,
    _persist_windows_utm_completion_audit,
    _persist_windows_utm_live_validation,
) = bind_utm_vision(services)


(
    _windows_proof_resolved_ref_path,
    _latest_windows_utm_proof_package_path,
    _windows_utm_completion_audit,
    _load_windows_utm_proof_package_for_verify,
    _verify_windows_utm_proof_package,
) = bind_utm_proof(services)


install_utm_preflight(app, services)


(
    _equipment_skill_registry,
    _equipment_runtime_service,
    _equipment_skill_authoring_job_manager,
    _run_equipment_skill_authoring_job,
    _launch_equipment_skill_authoring_job,
    _run_equipment_skill_deployment_job,
    _launch_equipment_skill_deployment_job,
) = bind_skill_jobs(services)


(
    _equipment_skill_model_snapshot,
    _annotate_equipment_skill_with_selected_model,
    _equipment_teaching_store,
    _equipment_teaching_targets,
    _generate_equipment_teaching,
    _compose_equipment_teaching_preview,
) = install_skill_teaching(app, services)


from app.equipment_teaching_api import create_router as _create_teaching_router
app.include_router(_create_teaching_router(
    _equipment_teaching_store(), _generate_equipment_teaching, _equipment_teaching_targets,
    _compose_equipment_teaching_preview))


(
    post_equipment_skill_annotation,
    _skill_split_source,
) = install_skill_editor(app, services)


_execute_equipment_skill_deployment = install_skill_deployment(app, services)


(
    _equipment_profile_registry,
    _equipment_skill_flow_store,
    _equipment_skill_flow_payload,
    _equipment_profile_workspace_settings,
    _write_equipment_profile_workspace_settings,
    _equipment_computer_use_endpoint_status,
    _equipment_computer_use_readiness,
    _equipment_profile_state,
) = bind_equipment_flows(services)


from app.device_selection import register as _register_experiment_devices


(
    _equipment_jobs_busy,
    _experiment_devices_busy,
    _experiment_press_paired,
) = bind_experiment_devices(services)


_register_experiment_devices(
    app, lambda: controller, lambda: _lerobot_bridge().profiles_list()["profiles"],
    lambda: _fleet_editor().fleet_payload(), _experiment_devices_busy, _experiment_press_paired,
)


(
    create_equipment_profile,
    _equipment_profile_metadata,
    _store_equipment_profile_evidence,
    put_equipment_profile_skill_flow,
    post_equipment_profile_preflight,
    get_equipment_profile_agentic_run,
    _reset_equipment_agentic_progress,
    post_equipment_profile_agentic_run,
    post_equipment_profile_agentic_run_cancel,
) = install_equipment_profiles(app, services)


from device_bridges.lab_equipment.host import install_lab_equipment_bridge

_LAB_EQUIPMENT_BRIDGE = install_lab_equipment_bridge(
    app, paths=RUNTIME_PATHS, tools=controller._deps.agent_context.tools,
    profile=lambda key: _equipment_profile_registry().get(key),
    flow=lambda key: _equipment_skill_flow_payload(key),
    preflight=lambda key: post_equipment_profile_preflight(key, EquipmentPreflightRequest()),
    run=lambda key, payload: post_equipment_profile_agentic_run(key, EquipmentAgenticRunRequest(**payload)),
    stop=lambda key: post_equipment_profile_agentic_run_cancel(key),
    latest=lambda key: _equipment_runtime_service().latest(profile_id=key),
)


install_equipment_checks(app, services)


(
    _printer_monitor,
    _pinned_monitor,
) = install_printer_status(app, services)


(
    _cleanup_orphan_bambu_video_ffmpeg,
    _cleanup_bambu_video_stream_processes,
    _shared_bambu_video,
    _capture_bambu_video_frame_bytes,
    get_printer_video_frame,
    get_printer_video_stream,
) = install_printer_video(app, services)


_priority_project_file_draft = install_printer_fleet(app, services)
install_lab_telemetry(app, services)


(
    _bambu_autoejection_camera_gate,
    post_printer_start_gate,
) = install_printer_start(app, services)


(
    _bambu_manipulation_consumer_readiness,
    _bambu_autoejection_handoff_payload,
    post_printer_spc_readiness,
) = install_printer_readiness(app, services)


install_printer_slicing(app, services)


(
    get_printer_material_priority,
    post_printer_bambu_autoejection_proof_template,
) = install_printer_settings(app, services)


install_windows_bridge(app, services)


_ROBOT_MONITOR_PUBLISHER: asyncio.Task | None = None
_ROBOT_MONITOR_OWNER = None


(
    get_lerobot_joint_telemetry_snapshot,
    _recording_active_cam_specimen_pose,
    stream_lerobot_joint_telemetry,
) = install_robot_monitor(app, services)


from app.lerobot_routes import install_lerobot_routes

install_lerobot_routes(
    app,
    bridge=lambda: _lerobot_bridge(),
    publish=lambda result: _publish_lerobot_result(result),
    call_tool=lambda *args, **kwargs: _call_lerobot_backend_tool(*args, **kwargs),
)


(
    post_lerobot_teleoperate_start,
    post_lerobot_teleoperate_stop,
    get_lerobot_rollout_config,
) = install_lerobot(app, services)


(
    _run_manipulation_agent_bridge,
    get_lerobot_manipulation_agent_config,
) = install_manipulation(app, services)


install_robot_datasets(app, services)


(
    post_knowledge_graphify_scan,
    post_knowledge_graphify_import,
) = install_knowledge(app, services)


get_planning_session = install_live_events(app, services)


get_planning_messages, post_planning_message = install_live_planning(app, services)
from workspaces.settings import settings_registry
controller._settings_registry = settings_registry(app)


register_live_conversation(live_messages, lambda: controller, planning=post_planning_message)
register_experimental_planning(live_messages, lambda: controller)
app.include_router(live_messages)


install_run_control(app, services)


restore_printer_wait_checkpoint = install_run_recovery(app, services)


install_run_records(app, services)


# Keep graph-only routes out of the active router and OpenAPI without touching
# historical graph files or the independent executable LangGraph API.
from knowledge.http_api import install_markdown_routes, retire_graph_routes
retire_graph_routes(app)
install_markdown_routes(app, store_factory=lambda: _markdown_store(),
                        run_root_factory=lambda: RUNTIME_PATHS.run_root,
                        memory_root_factory=lambda: KNOWLEDGE_MEMORY_ROOT)

from knowledge.source_api import install_source_routes, retire_manual_routes
from knowledge.source_runtime import SourceIngestionService, library_for as _source_library_for

_SOURCE_INGESTION_SERVICE = None


def _source_ingestion_service():
    global _SOURCE_INGESTION_SERVICE
    if _SOURCE_INGESTION_SERVICE is None:
        _SOURCE_INGESTION_SERVICE = SourceIngestionService(_source_library_for(
            library_root=RUNTIME_PATHS.memory_root / "knowledge/source_library",
            inbox_root=RUNTIME_PATHS.source_inbox_root, runtime_root=RUNTIME_PATHS.runtime_root),
            lambda: controller._deps.agent_context)
    return _SOURCE_INGESTION_SERVICE


retire_manual_routes(app)
install_source_routes(app, service_factory=_source_ingestion_service)

# Workspace v2 is deliberately public-Wiki-only until the hosting deployment
# injects a verified principal resolver.  Do not infer identity from a request
# address, header, URL, or request body.
from knowledge.context_service import KnowledgeContextService
from knowledge.workspace_api import install_workspace_routes, trusted_local_profile_resolver

_KNOWLEDGE_CONTEXT_SERVICE: KnowledgeContextService | None = None


def _knowledge_context_service() -> KnowledgeContextService:
    global _KNOWLEDGE_CONTEXT_SERVICE
    shared = getattr(controller._deps.agent_context, "knowledge_service", None)
    if isinstance(shared, KnowledgeContextService):
        return shared
    if _KNOWLEDGE_CONTEXT_SERVICE is None:
        _KNOWLEDGE_CONTEXT_SERVICE = KnowledgeContextService(RUNTIME_PATHS.repository_root,
            data_root=RUNTIME_PATHS.memory_root / "knowledge",
            wiki_corpus_root=RUNTIME_PATHS.system_root / "knowledge/wiki",
            wiki_source_root=RUNTIME_PATHS.repository_root)
    return _KNOWLEDGE_CONTEXT_SERVICE


install_workspace_routes(app, service_factory=_knowledge_context_service,
                         principal_resolver=trusted_local_profile_resolver())
