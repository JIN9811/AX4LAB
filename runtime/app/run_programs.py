"""Recover software for a selected Live run. No planning, motor or experiment start."""
import asyncio
from fastapi import HTTPException, Request, Response
from pydantic import Field, StrictBool
from app.device_selection import local
from app.saved_runs import Selection, ERRORS, idle, read, require
from experiments.workcell import Workcell
from orchestrator.state import Mode


def item(ready, note, *, loadable=False):
    return dict(ready=bool(ready), note=note, loadable=bool(loadable))


def recovered_models(state, body):
    """Older Live runs stored roles in both runtime snapshots but not run_metadata."""
    saved = state.run_metadata
    snapshot, plan = body["snapshot"], body["plan"]
    profile = snapshot["runtime"]
    require("models" not in saved and snapshot["state"]["run_id"]==state.run_id
            and profile["backend"] == saved["backend"] == plan["runtime"]["backend"]
            and profile["models"]==plan["runtime"]["models"] and profile["models"])
    return profile["models"]


def checkpoint_models(controller, state, version):
    from app.saved_runs import selection, digest, checkpoint_kind
    from app.compression_recovery import read as document
    path = selection(controller._deps.run_root,state.run_id)
    require(version and digest(path)==version)
    env = document(path)
    require(digest(path)==version)
    if checkpoint_kind(path) in {"scene_review", "return_review"}:
        stored = env["document"]
        snapshot = stored["snapshot"]
        if "runtime" not in snapshot and path.stem.startswith("return_review-"):
            # A late-review checkpoint may predate runtime capture. Its consumed
            # ancestor and the new planning transcript must agree on every role.
            from app.observation_history import verified
            from orchestrator.state import OrchestratorState
            previous = OrchestratorState.model_validate(snapshot["state"])
            require(previous.run_id == state.run_id and verified(path.parent.parent, previous))
            original = document(path.with_name("return_review.json"))
            snapshot = original["document"]["snapshot"]
            require(digest(path) == version)
        return recovered_models(state, {"snapshot":snapshot, "plan":stored["planning"]})
    return recovered_models(state, env.get("body",env))


async def models(services, state, guard, version=None):
    """Use the saved role bindings and existing operator Load path. Never switch endpoints."""
    ctx = services.controller._deps.agent_context
    saved = state.run_metadata
    if (saved.get("backend") or {}).get("name") != ctx.active_backend:
        return item(False, "Backend changed")
    if ctx.active_backend != "vllm":
        return item(True, "External provider")
    client = ctx.primary_backends["vllm"]
    connections = services._llm_connections()
    roles = saved["models"] if "models" in saved else await asyncio.to_thread(
        checkpoint_models, services.controller, state, version)

    def bindings():
        current = services.controller._runtime_profile()["models"]
        registered = {r["id"]: r for r in connections.public()["endpoints"]}
        refs = {}
        for role in ("orchestrator", "worker"):
            row = roles[role]
            key = row["endpoint_id"]
            reg = registered[key]
            require(current.get(role) == row and row["primary"] == "endpoint:" + key
                    and reg["provider"] == "vllm" and reg["model"] == row["served_model"])
            refs[row["primary"]] = (reg["model"], reg.get("management_id"))
        return refs

    targets = bindings()
    await client.refresh_serving(list(targets))
    if guard:
        for ref, (_, managed) in targets.items():
            if managed and not client.is_serving(ref):
                guard()
                async with connections.lifecycle("load"):
                    guard()
                    require(bindings() == targets)
                    if not client.is_serving(ref):
                        result = await services.controller.load_runtime_model(ref)
                        if not result.get("ok"):
                            return item(False, "Load failed", loadable=True)
        guard()
        require(bindings() == targets)
        await client.refresh_serving(list(targets))
    missing = [ref for ref in targets if not client.is_serving(ref)]
    return item(not missing, "Offline" if missing else ", ".join(dict.fromkeys(v[0] for v in targets.values())),
                loadable=any(targets[ref][1] for ref in missing))


async def camera(bridge, guard):
    status = (await asyncio.to_thread(bridge.status)).get("status")
    if status == "stopped" and guard:
        guard()
        if (await asyncio.to_thread(bridge.status)).get("status") == "stopped":
            guard()
            await asyncio.to_thread(bridge.start)
        status = (await asyncio.to_thread(bridge.status)).get("status")
    if status != "running":
        return item(False, "Stopped" if status == "stopped" else "Check camera", loadable=status=="stopped")
    for attempt in range(6 if guard else 1):
        if guard:
            guard()
        frame = await asyncio.to_thread(bridge.frame)
        if (frame.get("ok") and frame.get("runtime_status") == "running" and frame.get("frame_available")
                and frame.get("frame_timestamp") and frame.get("data_url")):
            return item(True, "Live")
        if guard and attempt < 5:
            await asyncio.sleep(1)
    return item(False, "No frame")


def missing_service(rows):
    """Planning owns torque. A missing controller is never a request to launch it."""
    from agents.manipulation.preparation import _inspect
    if not rows["workcell"]["connected"]:
        return "workcell"
    try:
        need = _inspect(rows)
    except RuntimeError:
        return None
    if need == "tasks":
        return need
    if need == "vision" and rows["tasks"]["status"]["backend"].get("connected"):
        return need
    return None


def start_helper(provider, cell, state, need, guard):
    guard()
    entry = cell.begin_support(state, need)
    try:
        guard()
        rows = provider.service_status()["services"]
        changed = missing_service(rows) != need
        if changed:
            # A helper may finish starting while we acquire its reservation.
            # Only a fully ready snapshot can replace the expected missing service.
            from agents.manipulation.preparation import _inspect
            require(rows[need].get("connected") is True and _inspect(rows) == "ready")
        guard()
    except Exception:
        cell.record_manual(entry, {"not_dispatched": True}, synchronous=True)
        raise
    if changed:
        require(cell.record_manual(entry, {"not_dispatched": True}, synchronous=True))
        return  # robot() reads a fresh status before reporting readiness.
    # Preserve the reservation on a timeout or unknown outcome, like other console starts.
    result = provider.service_action(need, "start", {"mode": "planning", "auto_reset_errors": False})
    require(cell.record_manual(entry, result, synchronous=True) and result.get("success") is True)


async def robot(services, state, guard):
    from agents.manipulation.preparation import _inspect
    provider = services._lerobot_bridge().rebot_provider
    started = set()
    while True:
        rows = (await asyncio.to_thread(provider.service_status))["services"]
        need = missing_service(rows)
        if not guard or not need or need in started:
            break
        guard()
        cell = Workcell(services.controller._deps.agent_context.paths.memory_root)
        await asyncio.to_thread(start_helper, provider, cell, state, need, guard)
        started.add(need)
    try:
        ready = _inspect(rows) == "ready"
    except RuntimeError:
        ready = False
    status = {k: rows[k].get("connected") is True for k in ("workcell", "controller", "planning", "tasks", "vision")}
    reason = ("Ready" if ready else "Controller offline" if not status["controller"]
              else "Check planning" if not status["planning"] else "Check robot services")
    backend = (rows["tasks"].get("status") or {}).get("backend") or {}
    recovery = backend.get("execution_recovery") or {}
    link = None
    home = (ready and recovery.get("state") == "ready" and recovery.get("home_hold") is True)
    if status["controller"] and rows["controller"].get("interrupted") and not ready:
        reason = "Controller connected · recovery required"
        from device_bridges.lerobot import owner_status
        try:
            fault = owner_status.snapshot(provider)
            if link := await asyncio.to_thread(owner_status.recovery_status, provider):
                reason = owner_status.recovery_message(link)
            errors = fault.get("feedback_errors") or {}
            if fault.get("controller_running") and not fault.get("enabled") and errors:
                for side in ("left","right"):
                    if str(errors.get(side,"")).startswith("Gripper encoder turn unresolved"):
                        reason = f"Controller connected · {side} gripper opening unknown"
                        break
        except (OSError,ValueError,KeyError,TypeError,AttributeError):
            pass
    reconciliation = None
    sample = None
    if guard and not link and not ready and status["controller"] and rows["controller"].get("interrupted") and not need:
        from agents.manipulation import can_link
        try:
            guard()
            if (backend.get("busy") is False and not (rows["tasks"].get("status") or {}).get("active_run")
                    and backend.get("environment") == "physical" and recovery.get("state") == "fault"):
                reconciliation = await can_link.reconcile_controller(services, state, guard)
                sample = reconciliation.get("mode_observation")
            guard()
        except ERRORS:
            sample = None
        if sample:
            reason += owner_status.mode_note(sample)
    if home:
        reason = "HOME · posture held · " + reason
    result = dict(**item(ready, reason, loadable=need is not None), connected=status, home_hold=home)
    if link:
        result["link_recovery"] = link
    if reconciliation:
        result["controller_review"] = reconciliation
    if sample:
        result["mode_observation"] = sample
    return result


def _next_check(state, proof, status):
    """Route observations, never grant execution or assume a completed movement."""
    if not status.get("connected", {}).get("controller"):
        step = "controller_offline" if "connected" in status else "verify_robot_services"
    elif not status.get("ready"):
        step = "verify_robot_services"
    elif (proof or {}).get("source_session"):
        step = "verify_return_receipt" if status.get("home_hold") else "home_hold_unverified"
    else:
        step = "recheck_run_readiness"
    return dict(run_id=state.run_id, loop_id=state.loop_count, next_action=step)


async def _followup(state, proof, status, guard):
    guard()
    result = _next_check(state, proof, status)
    review = status.get("controller_review") or {}
    if review.get("mode_observation") and not status.get("ready"):
        if review.get("status") == "observed":
            result["next_action"] = review["facts"]["next_action"]
        if (proof or {}).get("source_session") and proof.get("source"):
            from app import platen_return
            try:
                # Inspect the other outstanding prerequisite now. Never persist an execution token.
                result["paired_return_verified"] = bool(await platen_return.return_receipt(state, proof))
            except (*ERRORS, HTTPException):
                result["paired_return_verified"] = False
            guard()
    if result["next_action"] == "verify_return_receipt" and proof.get("source"):
        from app import platen_return
        try:
            token = await platen_return.robot_check(state, proof)
        except (*ERRORS, HTTPException):
            token = None
        guard()
        result["next_action"] = "review_disposal" if token else "return_receipt_unverified"
    return result


async def link_followup(services, state, proof, guard):
    """Read a fresh status even when the links were already up. Never replay the request."""
    guard()
    try:
        status = await robot(services, state, None)
    except (*ERRORS, HTTPException):
        status = item(False, "Robot status unavailable")
    return dict(**await _followup(state, proof, status, guard), robot=status)


async def programs(services, rid, version=None):
    c = services.controller
    state = c._state
    saved, kind, token, proof = await asyncio.to_thread(read, c, rid)
    require(saved.mode == Mode.LIVE and state.run_id == rid and state.mode == Mode.LIVE
            and state.experiment_id == saved.experiment_id and state.stage == saved.stage
            and state.loop_count == saved.loop_count and state.is_paused
            and state.current_experiment_spec.get("specimen_id") == saved.current_experiment_spec.get("specimen_id"))
    if version is not None:
        require(token == version)
    initial = state.model_copy(deep=True)

    def unchanged():
        require(c._state is state and state == initial and idle(c))
        if kind in {"qm_disposal", "results"}:
            require(saved == state)
    unchanged()
    guard = unchanged if version else None
    report = {}
    async def check(key, fn):
        unchanged()
        try:
            report[key] = await fn()
        except (*ERRORS, HTTPException):
            report[key] = item(False, "Check settings" if key == "model" else "Check service")
        unchanged()

    await check("model", lambda: models(services, saved, guard, token))
    if (kind not in {"results", "qm_analysis", "qm_knowledge", "qm_bo"}
            and (kind == "qm_disposal" or saved.current_experiment_spec.get("qm100t_trial"))):
        await check("camera", lambda: camera(services._utm_runtime_bridge(), guard))
    if kind == "qm_disposal" and proof and guard:
        from app.qm_disposal import _check_ticket
        from app.platen_return import ticket
        checker = ticket if proof.get("source_session") else _check_ticket
        checker(state, c._deps.run_root / rid, c._deps.agent_context.paths.memory_root, proof["workflow"])
    from agents.manipulation import can_link
    from utils.utm_clear_cycle import matches
    ticket_row = state.run_metadata.get("workcell") or {}
    has_robot = (state.current_experiment_spec.get("experiment_devices",{}).get("robot") == can_link.RS
                 and matches(state, ticket_row) and "robot:" + can_link.RS in ticket_row.get("resources",[]))
    if has_robot or (kind == "qm_disposal" and proof):
        await check("can", lambda: can_link.prepare(services, state, guard))
    if kind == "qm_disposal" and proof:
        await check("robot", lambda: robot(services, state, guard if report["can"]["ready"] else None))
        if not guard and not report["robot"]["ready"] and not proof.get("source_session"):
            from app import hold_review
            try:
                fault = await hold_review.inspect(services, rid)
            except (*ERRORS, HTTPException):
                pass
            else:
                unchanged()
                report["robot"].update(incident=fault["incident"], note=fault["controller"]["fault"])
                if side := fault["controller"].get("reset_side"):
                    report["robot"]["reset_side"] = side
        report["robot"].update(await _followup(state, proof, report["robot"], unchanged))
        # Workcell recovery can replace the scene. Read the current platen once, after recovery.
        from device_bridges.lerobot import live_platen
        async def platen():
            surface = await asyncio.to_thread(live_platen.observe, services._lerobot_bridge().rebot_provider)
            return item(surface["ready"], surface["note"])
        await check("platen", platen)
    plc = services._plc_bridge_service().status()
    if plc.get("plc_layer_active"):
        good = (plc.get("connection_state") == "online" and plc.get("monitor_state") == "running"
                and plc.get("safety_state") == "normal" and not plc.get("active_estop_sources")
                and not plc.get("failure_code") and plc.get("sample_age_s") is not None
                and plc["sample_age_s"] <= plc["stale_after_s"])
        report["plc"] = item(good, "Online" if good else "Check connection")
    owners = {}
    review = report.get("robot", {}).get("controller_review") or {}
    if guard and review.get("status") == "observed":
        owners["manipulation_agent"] = review["facts"]
    # The standing passive failure observers are available even when a proposal
    # was declined. Do not dispatch a tool, infer approval or repeat telemetry.
    if (not guard or (review and not owners)) and not all(r["ready"] for r in report.values()):
        from agents.core.orchestrator.error_recovery import inspect_owners
        deps = getattr(c, "_deps", None)
        if getattr(deps, "agent_registry", None) is not None:
            owners = await inspect_owners(deps.agent_context, state, deps.agent_registry)
            unchanged()
            owner = owners.get("manipulation_agent") or {}
            native = owner.get("native_observation", {})
            robot_item = report.get("robot")
            if robot_item and not robot_item["ready"]:
                for side in ("left", "right"):
                    row = native.get(side, {})
                    if row.get("gripper_turn") == "unresolved":
                        robot_item["note"] += f" · {side} arm 6/6"
                        if row.get("optical"):
                            robot_item["note"] += f" · D405 ≈ {row['optical']['gap_mm']:.1f} mm"
                if (owner.get("handoff") or {}).get("missing_targets"):
                    robot_item["note"] += " · HOLD target missing"
                sample = owner.get("mode_observation") or owner.get("last_mode_observation")
                if sample and not robot_item.get("mode_observation"):
                    from device_bridges.lerobot.owner_status import mode_note
                    robot_item["note"] += mode_note(sample)
                if review := owner.get("target_review"):
                    robot_item["target_review"] = review
                    robot_item["note"] += " · " + {
                        "absent":"No saved sample for this fault",
                        "ambiguous":"Conflicting fault records",
                        "matched":"Fault sample for diagnosis only",
                        "unreadable":"Fault archive unreadable",
                    }[review["archive"]]
                if review or owner.get("next_action") in {"review_motor_fault_flags", "reconcile_controller_targets",
                                               "reconcile_running_motor_targets"}:
                    robot_item["next_action"] = owner["next_action"]
    return dict(ok=True, run_id=rid, version=token, programs=report, device_owners=owners,
                ready=all(r["ready"] for r in report.values()), actuation_performed=False)


class LinkRecovery(Selection):
    controller_pid: int = Field(gt=1)
    reconnect_feedback: StrictBool = False


def install(app, services):
    from app import hold_review
    hold_review.install(app, services)

    @app.get("/api/saved-runs/{rid}/programs")
    async def status(request: Request, response: Response, rid: str):
        local(request)
        response.headers["Cache-Control"] = "no-store"
        if services.controller._error_resume_lock.locked():
            raise HTTPException(409, "Preparation in progress. Refresh in a moment.")
        try:
            return await programs(services, rid)
        except ERRORS as exc:
            raise HTTPException(409, "Refresh to check the restored run.") from exc

    @app.post("/api/saved-runs/{rid}/programs")
    async def prepare(request: Request, rid: str, command: Selection):
        local(request)
        lock = services.controller._error_resume_lock
        if lock.locked():
            raise HTTPException(409, "Preparation in progress. Refresh in a moment.")
        async with lock:
            try:
                return await programs(services, rid, command.version)
            except ERRORS as exc:
                raise HTTPException(409, "Preparation stopped. Refresh to check the restored run.") from exc


    @app.post("/api/saved-runs/{rid}/recover-links")
    async def recover_links(request: Request, rid: str, command: LinkRecovery):
        from agents.manipulation import can_link
        local(request)
        c = services.controller
        if c._error_resume_lock.locked():
            raise HTTPException(409, "Another preparation is running")
        async with c._error_resume_lock:
            try:
                state = c._state
                saved, _, version, proof = await asyncio.to_thread(read, c, rid)
                baseline = state.model_copy(deep=True)
                def guard():
                    require(state is c._state and state == baseline and idle(c) and state.run_id == rid
                            and state.is_paused and state.mode == Mode.LIVE and saved == state
                            and command.version == version)
                guard()
                operation = {"feedback" if command.reconnect_feedback else "retire":command.controller_pid}
                task = asyncio.create_task(can_link.prepare(services,state,guard,**operation))
                try:
                    result = await asyncio.shield(task)
                except asyncio.CancelledError:
                    await task
                    raise
                response = dict(run_id=rid, can=result, motion_requested=False)
                if result.get("ready") is True or result.get("status") == "feedback_incomplete":
                    try:
                        response["followup"] = await link_followup(services, state, proof, guard)
                    except (*ERRORS, HTTPException):
                        # The link receipt remains valid even when the selected run changed.
                        response["followup"] = dict(run_id=rid, next_action="refresh_run")
                return response
            except ERRORS as exc:
                raise HTTPException(409,"Link recovery unavailable. Check the current run and controller.") from exc
