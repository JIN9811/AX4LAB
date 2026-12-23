"""Opt-in CAD after a closed Live result. No printer assignment, loop advance or device tools."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from agents.bo.design_only import KEY, exploration_seed
from agents.bo.design_only import Exploration as Exploration
from orchestrator.approval_binding import fingerprint
from orchestrator.cycle_progress import planned_cycles
from orchestrator.state import Mode, Stage
from utils.printing_requirements import file_digest

LOG = logging.getLogger(__name__)


def review(view, request):
    stages = {
        "design",
        "specimen",
        "vision",
        "manipulation",
        "equipment",
        "analysis",
        "knowledge",
        "bo",
        "guardian",
    }
    if not all(
        view.get(k) for k in ("cas_scale", "removal", "task", "utm", "existing_specimen")
    ) or not stages.issubset(view["stages"]):
        raise ValueError("Design-only exploration requires the complete supplied specimen route.")
    return dict(
        schema="ax4lab.design_exploration.v1",
        bounds=request.model_dump(exclude={"seed"}),
        sampling=({"policy": "per_run_v1"} if request.seed is None else {"policy": "fixed", "seed": request.seed}),
        size=list(view["size"]),
        geometry="gyroid",
        output="design_only",
    )


def bind(owner, boundary, request):
    # Only the already checked workcell command reaches this binding.
    source = dict(review=request, boundary=boundary["key"], run_id=owner._state.run_id)
    boundary[KEY] = dict(source, digest=fingerprint(source))


def plan(state, proof):
    """Accept only the current BO owner's signed-off design proposal."""

    m, spec = state.run_metadata, state.current_experiment_spec
    boundary = m["orchestrator_planning_boundary"]
    request = boundary[KEY]
    review = request["review"]
    release = m.get("fixture_release") or {}
    report = m.get("bo_agent") or {}
    size = spec["specimen_size_mm"]
    identity = dict(
        run_id=state.run_id,
        experiment_id=state.experiment_id,
        loop=0,
        cycles=1,
        csv_sha256=m["equipment_handoff"]["sha256"],
        specimen_id=spec["specimen_id"],
    )
    if (
        state.mode != Mode.LIVE
        or state.stage != Stage.COMPLETE
        or state.is_paused
        or state.stop_requested
        or state.safe_stop_requested
        or state.emergency_stop_requested
        or state.loop_count != 1
        or planned_cycles(state) != 1
        or m.get("specimen_pipeline")
        or not boundary.get("workcell_review_required")
        or request["digest"]
        != fingerprint(dict(review=review, boundary=boundary["key"], run_id=state.run_id))
        or review.get("schema") != "ax4lab.design_exploration.v1"
        or review.get("size") != size
        or (review.get("geometry"), review.get("output")) != ("gyroid", "design_only")
        or spec.get("existing_specimen") is not True
        or spec.get("geometry_role") != "reference_only"
        or release.get("released") is not True
        or release.get("run_id") != state.run_id
        or release.get("specimen_id") != spec["specimen_id"]
        or release.get("loop_id") != 0
        or report.get("ok") is not True
        or report.get("optimization_phase") != "final_report"
        or report.get("next_design_request")
        or proof.get("decision") not in ("continue", "stop")
        or not proof.get("guardian_sha256")
        or proof.get("completed") != ["analysis", "knowledge", "bo"]
        or any(proof.get(k) != v for k, v in identity.items())
    ):
        raise ValueError(
            "Missing matching accepted measurement, clearance and final Guardian review."
        )
    decision = report["decision"]
    advice = decision["design_only"]
    observation = decision["observation"]
    if (
        advice["review_digest"] != request["digest"]
        or advice["bounds"] != review["bounds"]
        or advice["used_as_training_point"] is not False
        or advice.get("seed") != exploration_seed(review, identity)
        or advice["source"]["observation_id"] != observation["observation_id"]
        or observation.get("parameters") != {}
        or any(advice["source"][k] != v for k, v in identity.items() if k != "cycles")
        or advice["geometry_request"]["specimen_size_mm"] != size
    ):
        raise ValueError("Final BO advice and measured observation differ")
    return dict(advice, completion=proof)


async def complete(controller):
    """A CAD error must not reopen a completed physical cycle."""
    from app import result_continuation
    from app.run_recovery import run_directory

    state = controller._state
    if KEY not in (state.run_metadata.get("orchestrator_planning_boundary") or {}):
        return
    root, rid = controller._deps.run_root, state.run_id
    try:
        proof = await asyncio.to_thread(result_continuation.completion, root, rid)
        proposal = await asyncio.to_thread(plan, state, proof)
        run = run_directory(root, rid, exact_child=True)
        result = await publish(controller, run, proposal)
        if (
            controller._state is not state
            or await asyncio.to_thread(plan, state, proof) != proposal
        ):
            raise ValueError("Experiment changed while creating the preview")
        message = (
            f"Next design ready · Gyroid · cell {result['cell_size_mm']:.4g} mm · "
            f"wall {result['wall_thickness_mm']:.4g} mm · independent initial design. "
            "No print scheduled."
        )
    except Exception as exc:
        LOG.exception("Next design unavailable for %s", rid)
        result = dict(status="unavailable", print_scheduled=False, reason=type(exc).__name__)
        message = "Trial finished. Check the final receipts and CAD validation. No print scheduled."
    if controller._state is not state:
        return
    state.run_metadata[KEY] = result
    await controller._append_planning_message(
        dict(
            role="design_ai",
            content=message,
            surface=["chat"],
            ok=result["status"] == "ready",
            timestamp=datetime.now(timezone.utc).isoformat(),
            next_design_preview=result,
        ),
        event_type="planning_handoff",
        message=message,
        level="INFO" if result["status"] == "ready" else "WARNING",
    )


class GeometryTools:
    """Expose only the Design module's registered geometry tool to this final graph step."""

    tool = "geometry.generate_metamaterial_stl"

    def __init__(self, original, current):
        self.original, self.current = original, current

    def list_tools(self):
        return [self.tool]

    def call(self, name, payload):
        if name != self.tool or not self.current():
            raise ValueError("Only the current design may publish its geometry.")
        return self.original.call(name, payload)

    def resource(self, name):
        return None

    def queue_status(self):
        return self.original.queue_status()


def _check(run, proposal, result):
    """Require unmodified BO → Design → Workspace → Planning files, even on replay."""
    from workspaces.design.jobs import contained

    decision = run / "bo/bo_decision.json"
    approved = {k: v for k, v in proposal.items() if k != "completion"}
    if (
        file_digest(decision) != proposal["completion"]["bo_sha256"]
        or json.loads(decision.read_bytes()).get("design_only") != approved
    ):
        raise ValueError("BO decision changed")
    if result is None:
        return
    manifest = contained(run, run / result["manifest"])
    execution = json.loads(manifest.read_bytes())
    record = json.loads(contained(run, manifest.with_name("result.json")).read_bytes())
    spec = record["data"]["experiment_spec"]
    receipt = spec["geometry_receipt"]
    expected = receipt["artifacts"]["stl"]["sha256"]
    if (
        result["proposal_sha256"] != fingerprint(proposal)
        or result["print_scheduled"] is not False
        or execution["agent"] != "design_agent"
        or execution["run_id"] != run.name
        or execution["status"] != "completed"
        or execution["execution_id"] != result["execution_id"]
        or record["data"]["design_decision"]["status"] != "accepted"
        or spec["geometry_request"] != approved["geometry_request"]
        or receipt["request"] != spec["geometry_request"]
        or receipt["final_geometry_valid"] is not True
        or result["stl_sha256"] != expected
        or file_digest(contained(run, run / result["artifact"])) != expected
        or file_digest(contained(run, run / result["image"]))
        != spec["geometry_result"]["render_receipt"]["image_sha256"]
    ):
        raise ValueError(
            "Next Design publication no longer matches its registered owner or geometry"
        )


async def publish(controller, run, proposal):
    """Execute exactly the ordinary planning Design step, on the same run and graph."""
    from copy import copy
    from dataclasses import replace

    from utils.compute_pool import compute_async

    parent = controller._state
    key = fingerprint(proposal)
    work = run / "next_design"
    receipt = work / "result.json"
    if work.is_symlink() or receipt.is_symlink():
        raise ValueError("Unexpected Design output folder")
    if receipt.is_file():
        existing = json.loads(receipt.read_bytes())
        await asyncio.to_thread(_check, run, proposal, existing)
        return existing
    await asyncio.to_thread(_check, run, proposal, None)

    def current():
        return (
            controller._state is parent
            and parent.stage == Stage.COMPLETE
            and not parent.is_paused
            and not (
                parent.stop_requested
                or parent.safe_stop_requested
                or parent.emergency_stop_requested
            )
        )

    if not current():
        raise ValueError("The original result is no longer current")
    work.mkdir(exist_ok=False)
    (work / "request.json").write_text(
        json.dumps(proposal, ensure_ascii=False, allow_nan=False, indent=2)
    )
    # The ordinary Design graph advances its local cursor to Specimen. Keep the
    # completed measurement and physical loop budget immutable on the parent.
    controller._run_owner_catalog()
    owner = copy(controller)
    owner._state = parent.model_copy(deep=True)
    owner._append_planning_message = controller._append_planning_message
    owner._broadcast_event = controller._broadcast_event
    base = controller._deps.agent_context
    context = replace(
        base,
        tools=GeometryTools(base.tools, current),
        owner_current_state=lambda: (
            owner._state if current() and base.owner_current_state() is parent else None
        ),
    )
    owner._deps = replace(controller._deps, agent_context=context)
    owner._workcell_camera = None
    owner._run_workcell = None
    owner._rs_startup_permit = None
    owner._state.run_metadata[KEY] = dict(
        status="design_only", print_scheduled=False, proposal_sha256=key
    )
    size = proposal["specimen_size_mm"]
    constraints = dict(
        geometry_request=proposal["geometry_request"],
        specimen_size_mm=size,
        max_specimen_size_mm=size,
        utm_fixture_limit_mm=size,
    )
    spec = await owner._run_planning_design_stage(
        previous_spec=None,
        design_constraints=constraints,
        cycle_index=parent.loop_count + 1,
        total_cycles=planned_cycles(parent),
        emit_handoff=True,
        publication_only=True,
    )
    if not current() or spec.get("specimen_id") == parent.current_experiment_spec["specimen_id"]:
        raise ValueError("Stale or duplicate next design")
    data = owner._state.run_metadata["design_agent_payload"]
    archive = data["artifact_execution"]
    geometry = spec["geometry_result"]
    checks = spec["geometry_receipt"]["checks"]
    if checks["inspection"] == "over_limit":
        raise ValueError("Next design exceeds the mesh inspection budget")
    wall = await compute_async(
        "geometry.wall_sample", dict(stl_path=geometry["stl_path"], minimum_mm=0.4)
    )
    if wall["status"] != "pass" or wall["stl_sha256"] != checks["stl_sha256"] or not current():
        raise ValueError("Next design wall evidence did not pass")
    files = await asyncio.to_thread(owner._write_planning_artifacts, spec)
    result = dict(
        status="ready",
        run_id=run.name,
        agent=archive["agent"],
        execution_id=archive["execution_id"],
        manifest=archive["manifest_path"],
        decision=data["design_decision"]["status"],
        print_scheduled=False,
        specimen_id=spec["specimen_id"],
        candidate_id=spec["candidate_id"],
        artifact=Path(files["stl_path"]).relative_to(run).as_posix(),
        image=Path(files["preview_image_path"]).relative_to(run).as_posix(),
        stl_sha256=checks["stl_sha256"],
        proposal_sha256=key,
        cell_size_mm=proposal["cell_size_mm"],
        wall_thickness_mm=proposal["wall_thickness_mm"],
        used_as_training_point=False,
        wall=wall,
    )
    await asyncio.to_thread(_check, run, proposal, result)
    if not current():
        raise ValueError("Stopped before design publication")
    with receipt.open("x") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2, allow_nan=False)
    return result
