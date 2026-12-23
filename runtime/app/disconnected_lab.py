"""Private namespace-only virtual laboratory API. No live dispatch implementation."""
import os
from pathlib import Path
from subprocess import TimeoutExpired
from threading import BoundedSemaphore
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import ValidationError

from app.live_lab_review import active_design_context, current_request, verify_selection
from app.run_recovery import run_directory
from experiments.disconnected_lab import cycle, sea
from experiments.disconnected_lab.trace import checkpoint_progress, read_trace, specimen_evidence
from experiments.disconnected_lab.contracts import Advance, LIVE_ARCHIVE_SOURCE, Reference, Resume, Review, digest
from objectives.store import ObjectiveConflict, ObjectiveNotFound
from orchestrator.state import Mode
from tools.repository_layout.sandbox import require_boundary


def make_router(current, templates):
    router=APIRouter(prefix="/api/runs/{run_id}/disconnected-lab")
    capture_reader = BoundedSemaphore(1)

    def directory(run_id):
        try: require_boundary()
        except (RuntimeError, OSError, ValueError) as exc:
            raise HTTPException(403,"A disconnected verification namespace is required") from exc
        controller=current()
        if controller._state.run_id!=run_id: raise HTTPException(409,"Wrong run")
        if controller._state.mode != Mode.TEST:
            raise HTTPException(409, "Disconnected rehearsal requires test mode")
        root = run_directory(controller._deps.run_root, run_id) / "disconnected_lab"
        if root.is_symlink() or (root / "checkpoint.json").is_symlink():
            raise HTTPException(409, "Unexpected rehearsal evidence location")
        return root

    def publication(specimen):
        from app.design_publication import required_publication
        return required_publication(current()._state, specimen)

    def sea_objective(run_id, expected, *, live_archive=False):
        if not expected and not live_archive:
            return None
        service = current()._deps.agent_context.tools.resource("objective.service")
        if service is None or service.store.load_binding(run_id) is None:
            if expected:
                raise ValueError("An approved SEA objective must be active for this run")
            return None
        try:
            compiled = service.compiled_for_run(run_id)
        except (ObjectiveNotFound, ObjectiveConflict) as exc:
            raise ValueError("The active objective binding could not be verified") from exc
        if expected and expected != compiled.objective_hash:
            raise ValueError("The active objective differs from the reviewed SEA hash")
        if not expected and "sea_protocol" not in compiled.spec.metadata:
            return None
        return compiled

    def load(root,ref):
        state=cycle.read(root/"checkpoint.json")
        if state["digest"]!=ref.digest: raise ValueError("Stale route digest")
        plan = state["plan"]
        if plan.get("research_branch") or plan.get("research_origin"):
            raise ValueError("This rehearsal cannot validate a research branch scope")
        checkpoint_progress(root, current()._state.run_id, state)
        if (plan.get("design") or {}).get("publication_sha256") != publication(plan["specimen_id"]):
            raise ValueError("The reviewed archive no longer matches its execution approval")
        if plan.get("plan_source") == LIVE_ARCHIVE_SOURCE:
            if verify_selection(current(), plan) != plan["live_context"]:
                raise ValueError("The Live graph or experimental setup changed. Reopen review.")
            if state.get("inflight"):
                raise ValueError("A stage outcome is unknown. Reconcile before continuing.")
        context = plan.get("sea")
        compiled = sea_objective(plan["run_id"], context["objective_hash"] if context else None,
                                 live_archive=plan.get("plan_source") == LIVE_ARCHIVE_SOURCE)
        if compiled and sea.reviewed_context(root.parent, plan, compiled) != context:
            raise ValueError("The SEA objective, loading interval or final geometry reference changed")
        if plan.get("sea_proposal_sha256"):
            from app.sea_followup import reviewed_profile
            reviewed_profile(current(), plan)
        return state, compiled

    def prepare(root, run_id, req, *, live_archive):
        owner = current()
        plan = cycle.prepare_plan(root, run_id, req, experiment_id=owner._state.experiment_id,
                                  session_id=owner._state.active_session_id,
                                  expected_publication=publication(req.specimen_id), live_archive=live_archive)
        if live_archive:
            plan["live_context"] = verify_selection(owner, plan)
        compiled = sea_objective(run_id, req.sea_objective_hash, live_archive=live_archive)
        if compiled:
            plan["sea"] = sea.reviewed_context(root.parent, plan, compiled, check_mesh=True)
            if "fem" in plan:
                _, curve, source = sea.fem_inputs(root.parent, plan["fem"], plan["sea"], plan["design"])
                sea.evidence_fidelity(compiled.registry.get(sea.METRIC), source)
                sea.loading_work(sea.source_curve(root.parent, curve, "fem"), plan["sea"]["interval_mm"][1])
        if req.sea_proposal_sha256:
            from app.sea_followup import reviewed_profile
            plan["live_context"] = active_design_context(owner, plan)
            reviewed_profile(owner, plan)
        return plan

    @router.get("/review", response_class=HTMLResponse, name="disconnected_review_preview")
    def preview(run_id: str, request: Request):
        root = directory(run_id)
        context = {"run_id": run_id}
        status = 200
        try:
            req = current_request(current()._state)
            plan = prepare(root, run_id, req, live_archive=True)
            key = digest(plan)
            trace = read_trace(root, run_id, current()._logger_bundle.json_log_path)
            context.update(plan=plan, key=key, trace=trace)
            if trace and (trace["digest"] != key or trace["inflight"]):
                raise ValueError("The existing review belongs to another route or has an unconfirmed outcome.")
            if trace is None:
                context.update(operation="review", payload={**req.model_dump(exclude_none=True), "live_preview": key})
            elif trace["status"] == "awaiting_approval":
                context.update(operation="approve", payload={"digest": key})
        except (KeyError, TypeError, ValueError, OSError) as exc:
            status = 409
            context["problem"] = str(exc) if isinstance(exc, ValueError) else "The archived Design or route evidence is unavailable."
        return templates.TemplateResponse(request=request, name="disconnected_review.html", context=context,
                                          status_code=status, headers={"Cache-Control": "no-store"})

    @router.get("/progress", name="disconnected_workcell_progress")
    def progress(run_id: str):
        from app.virtual_lab_progress import rehearsal
        root = directory(run_id)
        controller = current()
        try:
            result = rehearsal(root, run_id, controller._logger_bundle.json_log_path)
            if current() is not controller or directory(run_id) != root:
                raise ValueError("Rehearsal changed during inspection")
        except (KeyError, TypeError, ValueError, OSError, OverflowError) as exc:
            raise HTTPException(409, "Rehearsal history unavailable or inconsistent") from exc
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    @router.get("/trace", response_class=HTMLResponse, name="disconnected_run_trace")
    def trace(run_id: str, request: Request):
        root = directory(run_id)
        try:
            snapshot = read_trace(root, run_id, current()._logger_bundle.json_log_path)
        except (KeyError, TypeError, ValueError, OSError) as exc:
            raise HTTPException(409, "Stored rehearsal evidence could not be verified") from exc
        return templates.TemplateResponse(
            request=request, name="disconnected_run_trace.html",
            context={"trace": snapshot, "run_id": run_id},
            headers={"Cache-Control": "no-store"},
        )

    @router.get("/workcell-observations", name="b601_workcell_observations")
    def observations(
        run_id: str,
        request: Request,
        stage: Annotated[str, Query(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,59}$")],
        route_digest: Annotated[str, Query(pattern=r"^[a-f0-9]{64}$")],
        receipt_sha256: Annotated[str, Query(pattern=r"^[a-f0-9]{64}$")],
    ):
        root = directory(run_id)
        checkpoint = root / "checkpoint.json"
        if not checkpoint.is_file():
            raise HTTPException(409, "Select a reviewed B601 transfer first")
        if not capture_reader.acquire(blocking=False):
            raise HTTPException(409, "An observation inspection is already in progress")
        try:
            from experiments.disconnected_lab.observation_handoff import inspect_capture
            from experiments.disconnected_lab.observation_media import generation

            checkpoint_version = generation(checkpoint.stat())
            reference = Reference(digest=route_digest)
            load(root, reference)
            state = current()._state
            snapshot = read_trace(root, run_id, current()._logger_bundle.json_log_path)
            scene_path = os.environ.get("AX4LAB_B601_SCENE")
            scene_sha = os.environ.get("AX4LAB_B601_SCENE_SHA256")
            gripper_config = os.environ.get("AX4LAB_B601_GRIPPER_CONFIG")
            if not all((scene_path, scene_sha, gripper_config)):
                raise HTTPException(503, "Configure the reviewed USDZ, its SHA-256 and the gripper selection")
            scene, grippers = Path(scene_path), Path(gripper_config)
            if not scene.is_file() or not grippers.is_file():
                raise HTTPException(503, "Reviewed USDZ or gripper selection unavailable")
            result = inspect_capture(root, snapshot, node=stage, route_digest=route_digest,
                                     receipt_sha256=receipt_sha256, scene=scene, scene_sha=scene_sha,
                                     grippers=grippers)
            if (current()._state is not state or directory(run_id) != root
                    or generation(checkpoint.stat()) != checkpoint_version):
                raise HTTPException(409, "Run state changed during inspection; reopen the trace")
            load(root, reference)

            def artifact(path):
                return request.url_for("get_runtime_run_artifact_file", run_id=run_id, artifact_path=path).path

            result["source_receipt_url"] = artifact(f"disconnected_lab/{stage}.json")
            for track in result["media"].values():
                track["url"] = artifact("disconnected_lab/b601_capture/" + track["file"])
            return JSONResponse(result, headers={"Cache-Control": "no-store"})
        except FileNotFoundError as exc:
            raise HTTPException(404, "A required local capture or input is absent") from exc
        except ImportError as exc:
            raise HTTPException(503, "Offline workcell reader dependency unavailable") from exc
        except ValidationError as exc:
            field = ".".join(map(str, exc.errors(include_input=False)[0]["loc"]))
            raise HTTPException(409, f"Invalid observation manifest field: {field}") from exc
        except (ValueError, KeyError, IndexError, TypeError, RuntimeError, OSError, TimeoutExpired) as exc:
            raise HTTPException(409, "The B601 stage or synchronized observation evidence could not be verified") from exc
        finally:
            capture_reader.release()

    @router.get("/provenance")
    def provenance(run_id: str, fem_result: str | None = None):
        root = directory(run_id)
        try:
            return specimen_evidence(root, run_id, current()._logger_bundle.json_log_path, fem_result)
        except (KeyError, TypeError, ValueError, OSError) as exc:
            raise HTTPException(409, "Specimen evidence unavailable or inconsistent") from exc

    @router.get("/sea-observations/{source}")
    def sea_observation(run_id: str, source: Literal["utm", "fem"], digest: str):
        root = directory(run_id)
        try:
            if not (root / "checkpoint.json").is_file():
                raise ValueError("No reviewed SEA route")
            with cycle.access(root):
                state, compiled = load(root, Reference(digest=digest))
                return sea.completed_sources(root, state, compiled, digest, [source],
                                             current()._logger_bundle.json_log_path)[source]
        except (KeyError, TypeError, ValueError, OSError) as exc:
            detail = str(exc) if isinstance(exc, ValueError) else "Source evidence is missing or inconsistent"
            raise HTTPException(409, detail) from exc

    @router.post("/review", name="disconnected_review")
    async def review(run_id:str,req:Review):
        root=directory(run_id)
        if req.research_origin is not None:
            raise HTTPException(409, "This rehearsal cannot validate a research branch scope")
        try:
            with cycle.access(root):
                live_archive = req.live_preview is not None
                if live_archive and (not req.use_planning_design or (root / "checkpoint.json").exists()):
                    raise ValueError("Design selection or review state changed. Reopen review.")
                plan = prepare(root, run_id, req, live_archive=live_archive)
                if live_archive and digest(plan) != req.live_preview:
                    raise ValueError("The displayed Design or route changed. Reopen review.")
                state = cycle.save_review(root, plan)
            await current().emit_runtime_event(event_type="lab.route.reviewed", run_id=run_id,
                                               message="Disconnected route reviewed")
            return state
        except (OSError, ValueError, TypeError, KeyError) as exc: raise HTTPException(409,str(exc)) from exc

    @router.post("/approve", name="disconnected_approve")
    async def approve(run_id:str,req:Reference):
        root=directory(run_id)
        if req.branch_scope_sha256 is not None:
            raise HTTPException(409, "This rehearsal cannot validate a research branch scope")
        try:
            with cycle.access(root):
                state, _ = load(root,req)
                cycle.verify(root,state)
                if not state["approved"]:
                    state.update(approved=state["digest"],status="ready")
                    cycle.persist(root/"checkpoint.json",state)
                    await current().emit_runtime_event(event_type="lab.route.approved", run_id=run_id,
                                                       message="Disconnected route approved")
                return state
        except (OSError, ValueError, TypeError, KeyError) as exc: raise HTTPException(409,str(exc)) from exc

    async def dispatch(run_id,req,resume):
        root=directory(run_id)
        if req.branch_scope_sha256 is not None:
            raise HTTPException(409, "This rehearsal cannot validate a research branch scope")
        try:
            with cycle.access(root):
                state, _ = load(root,req)
                if resume and req.mass_attempt is not None and state["status"] == "waiting_mass":
                    stage = next(node["id"] for node in state["plan"]["route"]["steps"] if node["action"] == "cas.mass")
                    if state.get("attempts", {}).get(stage) != req.mass_attempt:
                        raise ValueError("The mass attempt changed. Refresh the trace before submitting.")
                controller = current()
                return await cycle.advance(root, state, req.mass, resume, controller.emit_runtime_event,
                    controller._deps.agent_context.tools.device_job_queue, controller._state.experiment_id,
                    controller._state.active_session_id)
        except (OSError,ValueError,TypeError,KeyError,ImportError) as exc: raise HTTPException(409,str(exc)) from exc

    @router.post("/run")
    async def run(run_id:str,req:Advance):
        return await dispatch(run_id,req,False)

    @router.post("/resume", name="disconnected_resume")
    async def resume(run_id:str,req:Resume):
        return await dispatch(run_id,req,True)

    return router
