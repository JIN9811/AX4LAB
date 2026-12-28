"""Read-only proposal for the next separately admitted manual intake.

The caller names runs, never trusted completions, device IDs or operator approvals.
Every proposal expires at the usual Chat, Workcell and dispatch checks.
"""

import asyncio
from contextlib import closing
import sqlite3
from time import monotonic
from types import SimpleNamespace
from typing import Annotated

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app import result_continuation, workcell_camera, workcell_review
from app.printer_wait_recovery import _park
from app.run_recovery import run_directory
from device_bridges.lerobot import saved_runs
from device_bridges.printer_fleet import dispatch
from experiments.removal import matches_identity
from experiments.resource_claims import action_key
from experiments.supplied_schedule import plan_next, result
from experiments.transfer_mass import job_id
from experiments.workcell import Workcell
from orchestrator.approval_binding import fingerprint
from orchestrator.result_evidence import _archived
from orchestrator.state import Mode, Stage


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    size: list[Annotated[float, Field(gt=0)]] = Field(min_length=3, max_length=3)
    limit: int = Field(ge=1, le=100)
    run_ids: list[Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,191}$")]] = Field(max_length=100)

    @model_validator(mode="after")
    def validate_series(self):
        if len(set(self.run_ids)) != len(self.run_ids) or len(self.run_ids) > self.limit:
            raise ValueError("Supply distinct runs up to the requested series length")
        return self


def _read(cell):
    # ClaimStore.busy() obtains a write transaction. A proposal must not do that.
    return closing(sqlite3.connect(cell.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2))


def _completed(root, cell, command):
    if not command.run_ids:
        return []
    receipts = []
    with _read(cell) as db:
        for rid in command.run_ids:
            proof = result_continuation.completion(root, rid)
            run = run_directory(root, rid, exact_child=True)
            state = SimpleNamespace(run_id=rid, experiment_id=proof["experiment_id"], loop_count=0,
                                    current_experiment_spec={"specimen_id": proof["specimen_id"]})
            specimen = _archived(state, run, "specimen")["specimen_result"]
            assignment = specimen["device_assignment"]
            action = assignment["action"]
            profile = assignment["printer_profile_id"]
            expected = (rid, 0, proof["specimen_id"])
            if (proof["run_id"] != rid or proof["loop"] != 0 or proof["cycles"] != 1
                    or proof["decision"] not in ("continue", "stop")
                    or proof["completed"] != ["analysis", "knowledge", "bo"]
                    or not all(proof.get(k) for k in ("guardian_sha256", "mass_sha256", "csv_sha256",
                                                       "clearance_session", "test_no", "timestamp"))
                    or not _park(specimen) or not job_id(specimen)
                    or (specimen["run_id"], specimen["loop_id"], specimen["specimen_id"]) != expected
                    or (action["run_id"], action["cycle"], action["specimen_id"]) != expected
                    or specimen["fabrication_report"]["digital_thread"]["geometry_request"]["specimen_size_mm"] != command.size
                    or not db.execute("""SELECT 1 FROM claims WHERE action=? AND digest=? AND profile_id=?
                            AND station=? AND revision=? AND resource=? AND task_id=? AND status='released'""",
                           (action_key(action), action["digest"], profile, assignment["station"],
                            assignment["revision"], assignment["resource"], job_id(specimen))).fetchone()):
                raise ValueError("Supplied run is incomplete or its assignment changed")
            receipts.append((proof["timestamp"], profile))
    return [profile for _, profile in sorted(receipts)]


def _occupied(cell):
    held = set(cell.occupied())
    if cell.path.exists():
        with _read(cell) as db:
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "manual_actions" in tables and db.execute("SELECT 1 FROM manual_actions").fetchone():
                held.add("utm_platen")
            if "claims" in tables:
                held.update(row[0] for row in db.execute(
                    "SELECT resource FROM claims WHERE status IS NULL OR status NOT IN ('released','aborted')"))
    return sorted(held)


def _idle(owner, service, *, reviewed):
    # The current ORC turn itself holds the planning lock in for_execution.
    # Workcell.preview already checked the pending ID before this internal call.
    if reviewed:
        if (owner._run_starting or owner._admitting_execution or owner._planning_handoff_active()
                or owner._run_task and not owner._run_task.done()):
            return False
    else:
        from app.live_conversation import idle
        idle(owner)
    state = owner._state
    if (state.mode != Mode.LIVE or state.stage not in (Stage.IDLE, Stage.COMPLETE)
            or state.stop_requested or state.emergency_stop_requested or state.safe_stop_requested
            or state.is_paused or state.run_metadata.get("active_safety_sources")
            or state.run_metadata.get("pending_specimen_input") or service.busy()
            or (state.run_metadata.get("guardian_recovery_wait") or {}).get("status") in {"waiting", "pending"}):
        return False
    return True


async def _candidate(manager, route):
    """A failed index entry or offline printer cannot contaminate another lane."""
    try:
        profile = manager.config.profile(route["printer"])
        if not profile.enabled or not profile.verified or profile.read_only:
            return None
        await saved_runs._check_pickup_task(saved_runs.Binding.model_validate(route["task"]))
        row = await asyncio.to_thread(dispatch.candidate, manager, profile, None)
        if row.get("ready") is not True or row.get("profile_id") != route["printer"]:
            return None
        return dict(row, age_sec=float(row["age_sec"])), monotonic()
    except (KeyError, OSError, ValueError, HTTPException, TypeError, RuntimeError, AttributeError, OverflowError):
        return None


async def _preview(service, command, *, workcell=None):
    owner = service.current()
    cell = Workcell(owner._paths.memory_root)
    try:
        completed = await asyncio.to_thread(_completed, owner._deps.run_root, cell, command)
    except (KeyError, IndexError, TypeError, OSError, ValueError, sqlite3.Error):
        return result("waiting", reason="UNVERIFIED_SERIES_RUN")
    if len(completed) == command.limit:
        return result("complete", completed=len(completed), limit=command.limit)
    state = owner._state
    if not _idle(owner, service, reviewed=workcell is not None):
        return result("waiting", reason="EXPERIMENT_BUSY")
    snapshot = service.snapshot()
    devices = workcell_review.selection(owner._paths.memory_root)
    if (workcell_review.requirements(owner) != (True, True)
            or not snapshot["roles"]["robot"]["policy_matches"]
            or not service.paired(devices["utm"])):
        return result("waiting", reason="DEVICE_NOT_ASSIGNED")
    if workcell is None:
        view = dict(devices=devices, issues=[])
        await workcell_review._inspect(owner, view, service, snapshot, True, True)
    else:
        view = workcell
        if devices != view["devices"] or snapshot["revision"] != view["device_revision"]:
            return result("waiting", reason="REVIEW_CHANGED")
    if view["issues"] or view["preparation_required"] or not view.get("routes"):
        return result("waiting", reason="WORKCELL_UNAVAILABLE")
    if not matches_identity(view.get("removal"), view.get("removal_identity")):
        return result("waiting", reason="REMOVAL_UNVERIFIED")
    camera = workcell_camera.choice(owner)
    if not camera or not camera.get("target_digest"):
        return result("waiting", reason="UTM_CAMERA_UNVERIFIED")
    manager = owner._bound_printer(None)
    policy = dispatch.snapshot(manager)
    # These are independent reads. Finish all probes before checking claims
    # and revisions, including when a status endpoint is unavailable.
    probes = await asyncio.gather(
        *(_candidate(manager, route) for route in view["routes"]),
        saved_runs._request("GET", "/status", "physical"),
        return_exceptions=True,
    )
    for probe in probes:
        if isinstance(probe, BaseException):
            raise probe
    *rows, status = probes
    backend = status["backend"]
    if (status.get("active_run") or backend.get("ready") is not True or backend.get("busy") is not False
            or backend.get("environment") != "physical" or backend.get("mode") != "planning"
            or backend.get("connected") is not True or backend.get("recovery_required") is not False
            or backend.get("attachment") or (backend.get("execution_recovery") or {}).get("home_hold") is not True):
        evidence = {}
        from experiments.device_selection import RS
        if (devices["robot"] == RS and not status.get("active_run") and backend.get("busy") is False
                and backend.get("environment") == "physical" and backend.get("mode") == "planning"
                and (backend.get("execution_recovery") or {}).get("state") == "fault"):
            from device_bridges.lerobot import owner_status
            if link := await owner_status.current_recovery(getattr(owner._deps, "agent_context", None)):
                evidence.update(robot_recovery=link, note=owner_status.recovery_message(link))
        elif devices["robot"] == RS:
            from device_bridges.lerobot import owner_status
            evidence.update(await owner_status.home_note(getattr(owner._deps, "agent_context", None), status))
        return result("waiting", reason="ROBOT_NOT_READY", **evidence)
    occupied = await asyncio.to_thread(_occupied, cell)
    if (service.current() is not owner or owner._state is not state or not _idle(owner, service, reviewed=workcell is not None)
            or service.snapshot()["revision"] != snapshot["revision"]
            or dispatch.snapshot(owner._bound_printer(None)) != policy
            or workcell_review.scale_binding(owner) != view["cas_scale"]
            or workcell_camera.choice(owner) != camera):
        return result("waiting", reason="REVIEW_CHANGED")
    now = monotonic()
    candidates = [dict(row, age_sec=row["age_sec"] + (now - at)) for row, at in filter(None, rows)]
    plan = plan_next(policy=policy, routes=view["routes"], candidates=candidates, occupied=occupied,
                     devices=dict(devices, scale=view["cas_scale"]["profile_id"]),
                     completed=completed, size=command.size, limit=command.limit)
    if plan["status"] == "proposed":
        plan.update(removal=view["removal"], removal_identity=view["removal_identity"],
                    vision_review=camera, device_revision=snapshot["revision"], flow_digest=view["flow_digest"],
                    scale_revision=view["cas_scale"]["revision"])
        request = command.model_dump()
        plan["reference"] = dict(request=request, proposal_sha256=fingerprint([request, plan]))
    return plan


async def preview(service, command, *, workcell=None):
    try:
        return await _preview(service, command, workcell=workcell)
    except HTTPException as exc:
        return result("waiting", reason="EXPERIMENT_BUSY" if exc.status_code == 409 else "WORKCELL_UNAVAILABLE")
    except (KeyError, ValueError, TypeError, RuntimeError, OSError, sqlite3.Error):
        return result("waiting", reason="WORKCELL_UNAVAILABLE")


async def _current(service, reference, *, workcell=None):
    if not isinstance(reference, dict) or set(reference) != {"request", "proposal_sha256"}:
        raise ValueError("Select the current schedule proposal.")
    command = Request.model_validate(reference["request"])
    fresh = await preview(service, command, workcell=workcell)
    if fresh["status"] != "proposed" or fresh["reference"] != reference:
        raise ValueError("The supplied specimen series or workcell changed. Refresh the schedule.")
    return fresh


async def for_chat(owner, reference):
    """Translate a fresh server proposal to the ordinary single-printer review."""
    from app import main, planning_printer
    service = main.app.state.experiment_devices
    if service.current() is not owner:
        raise ValueError("The Live controller changed.")
    proposal = await _current(service, reference)
    profiles, policy = planning_printer._profiles(owner)
    choice = planning_printer._selection(profiles, policy, proposal["route"]["printer"])
    if choice["station"] != proposal["route"]["station"]:
        raise ValueError("The proposed pickup station changed.")
    return dict(choice=choice, reference=proposal["reference"], ordinal=proposal["ordinal"])


async def verify_workcell(service, view, request, choice):
    """Recheck the Chat-selected pickup without ranking it against newly available printers."""
    reference = request["supplied_schedule"]
    routes = [r for r in view.get("routes", []) if r["printer"] == choice.get("profile_id")]
    proposal = await _current(service, reference, workcell=dict(view, routes=routes))
    route = proposal["route"]
    if (request["agreed_inputs"].get("existing_specimen") is not True
            or reference["request"]["size"] != view["size"]
            or choice.get("profile_id") != route["printer"] or choice.get("station") != route["station"]
            or route not in view["routes"]):
        raise ValueError("The proposed intake and Chat review must match.")
    view["supplied_schedule"] = dict(ordinal=proposal["ordinal"], limit=proposal["limit"],
                                     proposal_sha256=reference["proposal_sha256"])
