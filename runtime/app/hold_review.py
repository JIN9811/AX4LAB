"""Admit a field confirmation to the Manipulation owner. No task motion or automatic resume."""
import asyncio
from datetime import datetime, timezone
import logging

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from app.device_selection import local
from app.run_recovery import run_directory, claim_recovery
from app.saved_runs import ERRORS, idle, read, require
from experiments.workcell import Workcell
from orchestrator.approval_binding import fingerprint
from orchestrator.state import Mode, Stage


class Approval(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    version: str = Field(pattern="^[a-f0-9]{64}$")
    incident: str = Field(pattern="^[a-f0-9]{64}$")
    empty: bool
    hands: bool
    support: bool
    attending: bool
    restore_hold: bool


def identity(state, version, incident):
    return fingerprint([state.run_id, state.experiment_id, state.loop_count, version,
                        state.current_experiment_spec["specimen_id"],
                        state.run_metadata["mtc_execution"]["robot_run_id"], incident])


def approved(state, req, fault):
    from agents.core.orchestrator.error_recovery import stopped
    return (state.is_paused and state.mode == Mode.LIVE and not stopped(state)
            and req.empty and req.support and req.attending and req.hands and req.restore_hold
            and req.incident == identity(state, req.version, fault))


def authorized(state, req, fault, decision):
    return (approved(state, req, fault) and decision.get("owner") == "manipulation_agent"
            and decision.get("status") == "accepted" and decision.get("llm_used") is True
            and decision.get("scope_valid") is True and bool(decision.get("call_id"))
            and bool(decision.get("proposal_id")) and decision.get("request", {}).get("tool") == "recover_rs_hold"
            and decision["request"].get("arguments") == {"proposal_id": decision["proposal_id"]})


async def inspect(services, rid):
    from app.qm_receipts import completed_measurement
    from app.resume_routing import _guardian_resume_hold
    from device_bridges.lerobot import hold_recovery, saved_runs
    from experiments.device_selection import RS
    c = services.controller
    saved, kind, version, proof = await asyncio.to_thread(read, c, rid)
    require(kind == "qm_disposal" and not proof.get("source_session") and idle(c)
            and c._state == saved and saved.is_paused and saved.mode == Mode.LIVE and not _guardian_resume_hold(c)
            and saved.current_experiment_spec["experiment_devices"]["robot"] == RS)
    root, memory = c._deps.run_root, c._deps.agent_context.paths.memory_root
    run = run_directory(root, rid, exact_child=True)
    _, ticket = await asyncio.to_thread(completed_measurement, saved, run, memory, proof["workflow"])
    provider = services._lerobot_bridge().rebot_provider
    incident = await asyncio.to_thread(hold_recovery.inspect, provider)
    status = await saved_runs._request("GET", "/status", "physical")
    backend = status["backend"]
    latest = (await saved_runs._request("GET", "/runs", "physical"))["runs"][0]
    require(not status.get("active_run") and backend["busy"] is False and not backend.get("unresolved")
            and backend["connected"] and backend["environment"] == "physical" and backend["mode"] == "planning"
            and backend["execution_recovery"]["state"] == "fault" and not backend.get("attachment")
            and latest["id"] == proof["transfer_id"] and latest["status"] == "SUCCEEDED"
            and not await c._plc_service_start_rejection() and c._state == saved and idle(c))
    key = identity(saved, version, incident)
    require(not (run / "recovery" / ("hold-" + key + ".claim")).exists())
    return dict(version=version, incident=key, controller=incident, run_id=rid,
                transfer=proof["transfer_id"], measurement=ticket)


async def submit(services, rid, request):
    from agents.manipulation.decision import select_manipulation_tool
    from device_bridges.lerobot import hold_recovery
    c = services.controller
    saved = c._state
    baseline = saved.model_copy(deep=True)
    packet = await inspect(services, rid)
    fault = packet["controller"]
    require(request.version == packet["version"] and approved(saved, request, fault))
    # The decision is a real native MAN call. Never mutate the held experiment to store a proposal.
    ctx = c._execution_context_for_owner("manipulation_agent", Stage.MANIPULATION)
    payload = dict(profile_id=saved.current_experiment_spec["experiment_devices"]["robot"],
                   run_id=rid, specimen_id=saved.current_experiment_spec["specimen_id"],
                   robot_run_id=packet["transfer"], task_id="recover_rs_hold",
                   status=dict(operator=request.model_dump(), incident=fault, controller_idle=True,
                               robot_idle=True, transfer_complete=True, plc_normal=True, experiment_paused=True),
                   task_instruction="Restore the measured HOLD for this incident and report the verified controller state.")
    decision = await select_manipulation_tool(baseline.model_copy(deep=True), ctx, "recover_rs_hold", payload)
    evidence = {k: decision.get(k) for k in ("call_id", "model", "owner", "proposal_id", "status",
                                              "request", "scope_valid", "llm_used", "failure_code")}
    if not authorized(saved, request, fault, decision):
        logging.getLogger(__name__).warning("MAN declined HOLD recovery for %s: %s", rid, decision.get("error", "review"))
        return dict(ok=False, status="review", decision=evidence, actuation_performed=False)
    require(await inspect(services, rid) == packet and c._state is saved and saved == baseline)
    provider = services._lerobot_bridge().rebot_provider
    cell = Workcell(c._deps.agent_context.paths.memory_root)
    run = run_directory(c._deps.run_root, rid, exact_child=True)
    label = "hold-" + request.incident

    def guard():
        plc = services._plc_bridge_service().status()
        return bool(c._state is saved and saved == baseline and idle(c)
                    and authorized(saved, request, fault, decision)
                    and plc.get("safety_state") == "normal" and plc.get("connection_state") == "online"
                    and not plc.get("active_estop_sources") and not plc.get("failure_code")
                    and (not plc.get("plc_layer_active") or (plc.get("monitor_state") == "running"
                         and plc.get("sample_age_s") is not None and plc["sample_age_s"] <= plc["stale_after_s"])))

    def perform():
        entry = cell.reserve_hold_recovery(saved, packet["measurement"])
        try:
            require(guard())
            claim_recovery(run, label + ".claim", dict(packet=packet, decision=evidence,
                operator=request.model_dump(), confirmed_at=datetime.now(timezone.utc).isoformat()))
        except Exception:
            cell.record_manual(entry, {"not_dispatched": True})
            raise
        try:
            result = hold_recovery.recover(provider, fault, guard=guard, confirmed=request.restore_hold)
        except hold_recovery.RecoveryError as exc:
            claim_recovery(run, label + ".result", exc.evidence)
            # Unknown physical effects retain the reservation.
            if exc.evidence.get("status") == "blocked" and exc.evidence.get("attempted") == []:
                cell.record_manual(entry, {"not_dispatched": True})
            raise
        require(result["hold_verified"] is True and result["identity"] == fault)
        claim_recovery(run, label + ".result", result)
        require(cell.record_manual(entry, {"success": True}, synchronous=True))
        return dict(ok=True, status=result["status"], result=result, decision=evidence, run_id=rid)

    task = asyncio.create_task(asyncio.to_thread(perform))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await task
        raise


def install(app, services):
    route = "/api/saved-runs/{rid}/hold-review"

    @app.get(route)
    async def check(rid: str, request: Request):
        local(request)
        try:
            return await inspect(services, rid)
        except ERRORS as exc:
            raise HTTPException(409, "No eligible supported controller recovery.") from exc

    @app.post(route)
    async def confirm(rid: str, request: Request, command: Approval):
        local(request)
        lock = services.controller._error_resume_lock
        if lock.locked():
            raise HTTPException(409, "Recovery already in progress.")
        async with lock:
            try:
                return await submit(services, rid, command)
            except ERRORS as exc:
                logging.getLogger(__name__).exception("MAN controller review halted for %s", rid)
                raise HTTPException(409, "Check controller evidence and current workcell. Do not repeat.") from exc
