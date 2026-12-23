"""Local, versioned bindings for the installed graph, package, and Setup services."""
from __future__ import annotations

import asyncio
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from app.device_selection import ensure_idle, local
from app import supplied_schedule, workcell_review
from app.experimental_planning import ReviewRef
from graphs import GraphConfig
from orchestrator.approval_binding import fingerprint
from orchestrator.state import Stage

router = APIRouter(prefix="/api/experiments")
KEY = re.compile(r"exp_[a-f0-9]{24}_v[1-9][0-9]{0,8}")


@router.get("/workcell")
async def review_workcell(request: Request, response: Response, pending_id: str):
    from app import main
    local(request)
    response.headers["Cache-Control"] = "no-store"
    try:
        view = await workcell_review.preview(main.controller, pending_id)
        # Live status is for display only. Confirmation and Chat share the
        # configuration preview and never query motion through this endpoint.
        if view.get("existing_specimen") and not view.get("issues"):
            motion = await asyncio.to_thread(workcell_review._supplied_motion,
                                             main._printer_bridge_manager(), view["routes"][0]["printer"])
            if motion:
                return {**view, "printer_motion": motion}
        return view
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/workcell/supplied-schedule")
async def supplied_schedule_preview(request: Request, response: Response, command: supplied_schedule.Request):
    local(request)
    response.headers["Cache-Control"] = "no-store"
    return await supplied_schedule.preview(request.app.state.experiment_devices, command)


@router.get("/workcell/recovery")
async def review_recovery(request: Request, response: Response):
    from app import main
    local(request)
    response.headers["Cache-Control"] = "no-store"
    try:
        return await workcell_review.recovery(main.controller)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/workcell/recovery")
async def confirm_recovery(request: Request, command: workcell_review.RecoveryConfirmation):
    from app import main
    local(request)
    try:
        return await workcell_review.recovery(main.controller, command)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/workcell/proposal")
async def propose_workcell(request: Request, command: workcell_review.Proposal):
    from app import main
    local(request)
    ensure_idle(main.controller)
    try:
        return await workcell_review.propose(main.controller, command)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    except (RuntimeError, TimeoutError, OSError) as exc:
        raise HTTPException(503, "ORC unavailable. Select the queue manually.") from exc


@router.post("/workcell")
async def confirm_workcell(request: Request, command: workcell_review.Confirmation):
    from app import main
    local(request)
    ensure_idle(main.controller)
    try:
        return await workcell_review.confirm(main.controller, command)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


class Reference(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,95}$")
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")


class Select(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    graph_id: str
    revision: str
    current: Reference
    confirmed: StrictBool


class Save(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    display_name: str = Field(min_length=1, max_length=100)
    source_id: str | None = None
    graph: dict | None = None
    expected_graph_digest: str | None = None
    expected_module_digests: dict[str, str] | None = None
    review: ReviewRef | None = None


def root() -> Path:
    from app import main
    return main.controller._paths.memory_root / "experiment_library"


def saved(key):
    return bool(KEY.fullmatch(key))


def file_for(key):
    if not saved(key):
        raise HTTPException(404, "Unknown experiment.")
    path = root() / (key + ".json")
    if not path.is_file() or path.is_symlink():
        raise HTTPException(404, "Experiment revision not found.")
    return path


def read(key):
    path = file_for(key)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        seal = data.pop("seal")
        if fingerprint(data) != seal or data["graph"]["id"] != key:
            raise ValueError()
        GraphConfig.model_validate(data["graph"])
        return data
    except (KeyError, TypeError, ValueError, OSError) as exc:
        raise HTTPException(409, "Experiment integrity check failed. Restore the saved revision.") from exc


def _publish(key, record):
    directory = root()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=directory, mode="w", encoding="utf-8") as tmp:
        json.dump({**record, "seal":fingerprint(record)}, tmp, ensure_ascii=False, allow_nan=False)
        tmp.flush()
        os.fsync(tmp.fileno())
        try:
            os.link(tmp.name, directory / (key + ".json"))
        except FileExistsError:
            raise HTTPException(409, "This revision was already saved. Refresh the experiment list.")


def _composition(graph, info):
    from app import main
    service = main._package_service()
    catalog = service.catalog()
    if not catalog["ok"]:
        raise HTTPException(409, "Check installed agent and bridge packages.")
    owners = {(node.handler, (node.module_id or "").removeprefix("modules/")) for node in graph.nodes}
    agents = [{"id":a["id"], "version":a["version"]} for a in catalog["agent_packages"]
              if (a["handler"], a["agent_module"]["id"]) in owners]
    result = service.export_experimental({"schema":"ax4lab.experimental_package.v1", **info,
        "graph":graph.model_dump(mode="json"), "agent_packages":agents})
    if not result["ok"]:
        raise HTTPException(422, "; ".join(result["errors"]))
    package = result["package"]
    if GraphConfig.model_validate(package["graph"]) != graph:
        raise HTTPException(422, "Remove non-portable fields before saving the experiment.")
    return package


def context():
    """References only. Never contact a bridge, transfer an approval or persist a secret."""
    from app import main
    from app.device_capabilities import planning_review
    from app.route_equipment import skill_references
    owner = main.controller
    devices = main.app.state.experiment_devices.snapshot()
    from experiments.workcell import route
    cell = route(devices, owner._paths.memory_root)
    skills = skill_references(owner, installed_only=True)
    settings = main._read_workspace_settings(main.BO_WORKSPACE_SETTINGS_PATH)
    handling = planning_review(owner).get("handling", {})
    projection = {k:v["selected"] for k,v in devices["roles"].items()}
    service = owner._deps.agent_context.tools.resource("objective.service")
    binding = service.store.load_binding(owner._state.run_id) if service is not None else None
    store = getattr(owner, "_experimental_setup_store", None)
    blocks = store.snapshot()["blocks"] if store else []
    return {"devices":projection, "device_revision":devices["revision"],
            "objective":binding.model_dump(include={"objective_id", "version", "objective_hash"}) if binding else None,
            "setup_confirmed":sum(bool(b.get("confirmed_proposal_id")) for b in blocks),
            "setup_drafts":sum(bool(b.get("current_draft_proposal_id")) for b in blocks),
            "skills":len(skills["skills"]), "skills_revision":fingerprint(skills),
            "bo_revision":fingerprint(settings), "handling":handling, "workcell":cell}


def _dependencies(graph, ctx):
    from app import main
    deps = main._ide_revision(graph)
    stages = set(graph.stage_dispatch)
    if stages.intersection({"specimen", "manipulation", "equipment", "vision"}):
        deps["device_revision"] = ctx["device_revision"]
    if "equipment" in stages:
        deps["skills_revision"] = ctx["skills_revision"]
    if "bo" in stages:
        deps["bo_revision"] = ctx["bo_revision"]
    return deps


def _rev(graph, deps, provenance):
    return fingerprint([graph.id, deps, provenance])


def _row(graph, ctx, record=None):
    from app import main
    deps = _dependencies(graph, ctx)
    meta = graph.metadata
    info = (record or {}).get("info", {})
    provenance = (record or {}).get("origin", "installed")
    holds = []
    if record:
        holds = [k for k,v in record["dependencies"].items() if v != deps.get(k)]
        if not holds:
            result = main._package_service().import_experimental(
                {**record["package"], "graph":record["graph"]})
            if not result["ok"]:
                holds.append("package")
    review = provenance == "orc"
    gate = main._graph_live_dry_run_gate(graph)[0]
    live = not review and meta.get("executable_from_runtime_ide", graph.id == main.PRIMARY_RUNTIME_GRAPH_ID) is True
    approval = ((main.controller._state.run_metadata.get("runtime_approvals") or {}).get("reviewed_run") or {})
    approved = (review and approval.get("status") == "approved"
                and approval.get("request", {}).get("package_id") == graph.id)
    return {"id":graph.id, "name":info.get("display_name", graph.name),
            **({"approval_id":approval["approval_id"]} if approved else {}),
            "version":info.get("version", graph.version), "origin":provenance,
            "revision":_rev(graph, deps, provenance), "graph_digest":deps["graph_digest"],
            "modules":list(deps["module_digests"]), "stages":list(graph.stage_dispatch),
            "dry_run":gate, "live_enabled":live, "holds":holds,
            "review_only":review, "source_id":(record or {}).get("source_id"),
            "science":(record or {}).get("science", {}),
            "bindings":[b["id"] for b in (record or {}).get("package", {}).get("bindings", [])]}


def resolve(key, ctx=None):
    from app import main
    record = read(key) if saved(key) else None
    graph = main._load_runtime_graph_config(key)
    return graph, _row(graph, ctx if ctx is not None else context(), record)


def reference(row):
    return {"id":row["id"], "revision":row["revision"]}


def current():
    from app import main
    pinned = getattr(main.controller, "_experiment_selection", None)
    if pinned:
        return pinned
    return reference(resolve(main.controller._active_graph_id)[1])


def checked(ref):
    graph, row = resolve(ref["id"])
    if row["holds"] or reference(row) != ref:
        raise HTTPException(409, "Experiment or dependencies changed. Review and save a fresh revision.")
    return graph, row



@router.get("")
async def catalog(request: Request, response: Response):
    from app import main
    local(request)
    response.headers["Cache-Control"] = "no-store"
    ctx = context()
    rows = [_row(graph, ctx) for _, _, graph in main._graph_config_items()]
    invalid = []
    for path in sorted(root().glob("exp_*.json"), reverse=True):
        if saved(path.stem):
            try:
                rows.append(resolve(path.stem, ctx)[1])
            except (HTTPException, ValueError, OSError):
                invalid.append(path.stem)
    return {"experiments":rows, "selection":current(), "context":ctx, "unavailable":invalid}


def project_stages(base, authored):
    """Only an exact subset of registered dispatchers, never extra logical transitions."""
    ids = {node["id"] for node in authored["nodes"]}
    if (not base or not ids <= set(base.stage_dispatch) or
            not {"idle", "guardian", *base.terminal_stages} <= ids):
        raise ValueError("The selected graph lacks an installed stage or required terminal.")
    projected = base.model_copy(deep=True)
    projected.stage_dispatch = {k:v for k,v in base.stage_dispatch.items() if k in ids}
    projected.nodes = [node for node in projected.nodes if not node.stage or node.stage in ids]
    remaining = projected.node_ids
    projected.edges = [e for e in projected.edges if e.source in remaining and e.target in remaining]
    projected.transitions = {k:v for k,v in base.transitions.items() if k in ids and v in ids}
    return projected


def has_guardian_terminals(authored):
    predicates = {edge.get("when") for edge in (authored or {}).get("edges", []) if edge["source"] == "guardian"}
    return {"guardian_decision:stop", "guardian_decision:error"} <= predicates


def _review(owner, ref):
    from app.experimental_planning import review_summary
    from app.reviewed_run import ReviewedPlanRequest, reviewed_route
    try:
        report = review_summary(owner, ref)
        if set(report["holds"]) - {"installed_graph"}:
            raise HTTPException(409, "Resolve ORC checks: " + ", ".join(report["holds"]))
        _, draft = ref.resolve(owner)
        if not has_guardian_terminals(draft["authored_graph"]):
            raise HTTPException(409, "Revise in ORC: add explicit Guardian stop and error terminal routes.")
        _, _, native, _, _ = reviewed_route(owner, ReviewedPlanRequest(
            session_id=ref.session_id, review_digest=ref.review_digest), draft_only=True, package_draft=True)
        return GraphConfig.model_validate(native["graph"]), {
            k:report[k] for k in ("review_digest", "setup", "metrics", "operations", "stage_path")}
    except (ValueError, KeyError, TypeError, OSError) as exc:
        raise HTTPException(409, "Recheck the current ORC review and its Setup.") from exc


@router.post("")
async def save(request: Request, body: Save):
    from app import main
    local(request)
    owner = main.controller
    ensure_idle(owner)
    source = body.source_id
    science = {}
    if body.review:
        if source or body.graph is not None:
            raise HTTPException(422, "A sealed ORC review cannot include an editor payload.")
        graph, science = _review(owner, body.review)
        source = owner._active_graph_id
        base = main._load_runtime_graph_config(source)
    else:
        if not source or not body.expected_graph_digest or body.expected_module_digests is None:
            raise HTTPException(422, "Select and review a source graph first.")
        base = main._load_runtime_graph_config(source)
        main._require_ide_revision(base, body)
        try:
            graph = GraphConfig.model_validate(body.graph) if body.graph is not None else base.model_copy(deep=True)
        except ValueError as exc:
            raise HTTPException(422, "Invalid graph draft.") from exc
        if graph.id != source:
            raise HTTPException(409, "Draft does not match the source graph.")
    parent = read(source) if saved(source) else {}
    if parent.get("origin") == "orc" and not body.review:
        raise HTTPException(409, "Revise the sealed route in ORC. An IDE copy cannot remove review requirements.")
    if not body.review and graph.metadata.get("authored_review"):
        raise HTTPException(409, "Save authored proposals from ORC.")
    previous = parent.get("info", {})
    repeat = previous.get("display_name") == body.display_name
    ident = previous["id"] if repeat else "exp_" + uuid4().hex[:24]
    number = 1
    if repeat:
        number += max(int(p.stem.rsplit("_v", 1)[1]) for p in root().glob(ident + "_v*.json") if saved(p.stem))
    key = f"{ident}_v{number}"
    info = {"display_name":body.display_name, "id":ident, "version":f"1.0.{number-1}"}
    graph.id = key
    graph.metadata["experimental_package"] = info
    allowed = base.metadata.get("executable_from_runtime_ide", source == main.PRIMARY_RUNTIME_GRAPH_ID)
    if graph.metadata.get("safety") != base.metadata.get("safety"):
        raise HTTPException(409, "A package cannot replace the installed safety policy.")
    graph.metadata["executable_from_runtime_ide"] = (allowed is True and not body.review
        and graph.metadata.get("executable_from_runtime_ide", True) is True)
    package = _composition(graph, info)
    ctx = context()
    record = {"info":info, "origin":"orc" if body.review else "ide", "source_id":source,
              "saved_at":datetime.now(timezone.utc).isoformat(), "source_digest":main._graph_config_digest(base),
              "graph":package.pop("graph"), "package":package, "science":science,
              "review":body.review.model_dump() if body.review else None,
              "dependencies":_dependencies(graph, ctx)}
    _publish(key, record)
    return {"experiment":_row(graph, ctx, record), "activated":False}


def _switchable(owner):
    from app.planning_recovery import _idle_for_research
    from app.resume_routing import _guardian_resume_hold
    state = owner._state
    metadata = state.run_metadata
    if (owner._active_safety_sources() or _guardian_resume_hold(owner) or
            metadata.get("orchestrator_pending_handoff") or metadata.get("orchestrator_waiting_entry")):
        return False
    if state.stage != Stage.COMPLETE:
        return _idle_for_research(owner) and not state.loop_count
    # ensure_idle already excludes active tasks, pauses and outstanding specimen input.
    approvals = metadata.get("runtime_approvals") or {}
    return not (state.stop_requested or state.safe_stop_requested or state.emergency_stop_requested
                or owner._test_scenario.active or owner._planning_pending_request()
                or any(r.get("status") != "approved" for r in approvals.values()))


@router.post("/select")
async def select(request: Request, body: Select):
    from app import main
    local(request)
    owner = main.controller
    ensure_idle(owner)
    if not body.confirmed or body.current.model_dump() != current():
        raise HTTPException(409, "Experiment selection changed. Refresh before switching.")
    selected = {"id":body.graph_id, "revision":body.revision}
    graph, row = checked(selected)
    if row["review_only"]:
        raise HTTPException(409, "Use the original ORC review for disconnected execution.")
    if current() != selected:
        if not _switchable(owner):
            raise HTTPException(409, "Finish the current experiment and resolve pending controls before switching.")
        compiler = main._runtime_graph_compiler(graph)
        if compiler.validate():
            raise HTTPException(409, "Validate graph and modules in Runtime IDE first.")
        compiler.compile()
        owner.select_experiment(graph, main._graph_config_path(graph.id), selected, row["graph_digest"])
    owner._selected_experiment_name = row["name"]
    return {"ok":True, "selection":selected}


def match_review(request, native):
    """Rebuild from the sealed program; never trust an edited file as an approval."""
    from orchestrator.approval_binding import graph_config_digest
    key = request.package_id
    record = read(key)
    graph, row = resolve(key)
    ref = record.get("review") or {}
    if (row["holds"] or not row["review_only"] or not row["dry_run"]
            or request.review_digest != ref.get("review_digest") or request.session_id != ref.get("session_id")):
        raise ValueError("Recheck the original ORC session and dry-run the exact package.")
    rebuilt = GraphConfig.model_validate(native["graph"])
    rebuilt.id = key
    rebuilt.metadata["experimental_package"] = record["info"]
    if rebuilt != graph:
        raise ValueError("The saved experiment differs from the current reviewed program.")
    return {**native, "graph":rebuilt.model_dump(mode="json"), "graph_digest":graph_config_digest(rebuilt)}


class ReviewRun(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: str
    approval_id: str | None = Field(default=None, min_length=1, max_length=192)


@router.post("/{graph_id}/review")
async def request_review(request: Request, graph_id: str, body: ReviewRun):
    from app import main
    from app.reviewed_run import ReviewedPlanRequest, start
    local(request)
    owner = main.controller
    ensure_idle(owner)
    record = read(graph_id)
    _, row = checked({"id":graph_id,"revision":body.revision})
    if not row["review_only"] or not row["dry_run"]:
        raise HTTPException(409, "Dry-run the reviewed package first.")
    ref = ReviewRef.model_validate(record["review"])
    ref.resolve(owner)
    plan = ReviewedPlanRequest(package_id=graph_id, session_id=ref.session_id,
                              review_digest=ref.review_digest, approval_id=body.approval_id)
    return await start(owner, main.StartRunRequest(mode="test", reviewed_plan=plan), graph_id=graph_id)


def check_request(ref):
    from app import main
    if ref is None:
        if getattr(main.controller, "_experiment_selection", None):
            raise HTTPException(409, "Refresh Run Control to confirm the selected experiment.")
        return
    selected = ref.model_dump()
    if selected != current():
        raise HTTPException(409, "Experiment selection changed. Refresh Run Control.")
    checked(selected)


def admit(owner, graph_id, *, live):
    """Called before starting, then again inside the controller after asynchronous checks."""
    from app import main
    selected = getattr(owner, "_experiment_selection", None)
    if not selected and not saved(graph_id):
        return
    if not selected or selected["id"] != graph_id:
        raise HTTPException(409, "Select this experiment in Run Control before launching.")
    graph, row = checked(selected)
    if row["review_only"] or live and not row["live_enabled"]:
        raise HTTPException(409, "This experiment is not enabled for this launch path.")
    if (live or saved(graph_id)) and not row["dry_run"]:
        raise HTTPException(409, "Dry-run this exact experiment before launch.")
    if owner._active_graph_config() != graph:
        raise HTTPException(409, "Setup belongs to a different graph. Reselect the experiment.")


def handoff_hold(owner):
    """The legacy Live intake dispatches Design and Specimen itself, before the graph tail."""
    if not getattr(owner, "_experiment_selection", None):
        return None
    if hold := admission_hold(owner, owner._active_graph_id, live=True):
        return hold
    graph = owner._active_graph_config()
    for stage, target in (("idle", "design"), ("design", "specimen")):
        if (graph is None or target not in graph.stage_dispatch
                or graph.next_stage(stage, state_metadata=owner._state.run_metadata) != target
                or any(edge["to_stage"] != target for edge in graph.transition_candidates(stage))):
            return {"ok":False, "status":"blocked", "failure_code":"EXPERIMENT_ROUTE_MISMATCH",
                    "message":"Live Setup requires Idle → Design → Specimen. Use the selected graph in Run Control."}
    return None


def admission_hold(owner, graph_id, *, live):
    try:
        admit(owner, graph_id, live=live)
    except HTTPException as exc:
        return {"ok":False, "status":"blocked", "failure_code":"EXPERIMENT_CHANGED", "message":exc.detail}
