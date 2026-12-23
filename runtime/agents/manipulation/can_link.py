"""Use the existing registered dual-link API from MAN service preparation.

No motor actions or lock changes. The provider owns USB identity, calibration,
bit rate, process exclusivity and validation after a link change.
"""
import asyncio
from device_bridges.lerobot import owner_status
from experiments.device_selection import RS
from experiments.workcell import Workcell
from orchestrator.state import Mode, Stage
from .decision import select_manipulation_tool


def eligible(row):
    pair, links = row.get("pair") or {}, row.get("adapters") or []
    return (row.get("ready") is False and not row.get("error") and row.get("provisioned") is True
            and set(pair) == {"left","right"} and all(pair.values()) and len(set(pair.values())) == 2
            and len(links) == 2 and {x["serial"] for x in links} == set(pair.values())
            and len({x["interface"] for x in links}) == 2 and any(x["up"] is False for x in links)
            and all(type(x["up"]) is bool and (x["up"] or x["state"] == "STOPPED") for x in links))


def detached(provider, links, pid):
    """Only a completely offline pair, no task or tracking, same existing owner."""
    d = owner_status.snapshot(provider)
    owner = owner_status.controller(provider, links)
    if (not eligible(links) or any(a["up"] for a in links["adapters"])
            or owner.get("owner") != "registered_controller" or owner["controller_pid"] != pid
            or owner["joint_samples"] != 0 or not owner["fault"] or d["pid"] != pid
            or d["controller_running"] is not True or d["planning_support"] is not True
            or d["raw"] != {} or not d["fault"] or d["hold_requested"] is not True
            or d["local_trajectory"] is not False or d["local_trajectories"] or d["recovery"]["busy"]
            or any(not d["side_errors"].get(k) or d["tracking"][k] is not False
                   or d["teaching"][k]["phase"] != "HOLD" or d["commanded_velocity"][k] != [0.]*6
                   for k in ("left","right"))):
        raise ValueError("Registered planning session is not fully disconnected and idle")


def retire_offline(provider, links, pid, guard):
    """Use the registered planning manager to retire only its disconnected CAN owner."""
    from device_bridges.lerobot.hold_recovery import _paths, _planning
    paths = _paths(provider)
    plan = _planning(paths)
    if (plan.ROOT.resolve(),plan.RUNTIME.resolve()) != paths:
        raise ValueError("Registered planning roots differ")
    with plan.lifecycle_lock():
        manager = plan.Manager()
        if manager.owners() != [pid] or not manager.container_running():
            raise ValueError("Planning session changed")
        manager.wait_idle()
        guard()
        if provider.can_status() != links:
            raise ValueError("Links changed")
        detached(provider, links, pid)
        manager.stop_owner(pid)
        if manager.owners():
            raise ValueError("Controller termination not confirmed")


def apply(provider, cell, state, initial, guard, *, retire=None):
    guard()
    entry = cell.reserve_link_preparation(state)
    try:
        if not eligible(initial) or provider.can_status() != initial:
            raise ValueError("Registered CAN pair changed")
        if retire is not None:
            detached(provider, initial, retire)
        guard()
    except Exception:
        cell.record_manual(entry, {"not_dispatched":True})
        raise
    if retire is not None:
        try:
            retire_offline(provider, initial, retire, guard)
            if (provider.can_status() != initial
                    or owner_status.controller(provider,initial)["owner"] != "free"):
                raise ValueError("Original CAN owner shutdown unconfirmed")
            guard()
        except Exception as exc:
            return dict(status="unknown", note=str(exc)[:200])
    try:
        result = provider.can_on()
    except (ValueError, RuntimeError, OSError) as exc:
        # The provider positively identifies pre-dispatch refusals. Never
        # retry on an ambiguous timeout or issue a reset to force ownership.
        if getattr(exc, "not_dispatched", False) is True:
            cell.record_manual(entry, {"not_dispatched":True})
            return dict(status="refused", not_dispatched=True, note=str(exc)[:240])
        return dict(status="unknown", note="CAN activation unconfirmed")
    if result.get("ready") is True and result.get("pair") == initial["pair"]:
        if cell.record_manual(entry, {"success":True}, synchronous=True):
            return dict(status="connected", note="Registered CAN links up")
    return dict(status="unknown", note="CAN activation unconfirmed")



def offline_controller(provider, links, previous):
    from pathlib import Path
    import json
    if links.get("ready") is not True or owner_status.controller(provider,links)["owner"] != "free":
        raise ValueError("CAN unavailable or a controller is already connected")
    last = json.loads((Path(provider.paths.state_root)/"hardware-sink-status.json").read_bytes())
    if (last["pid"] != previous or last["adapter_serials"] != links["pair"]
            or last["controller_running"] is not False or last["planning_support"] is not True
            or not last["fault"] or last["raw"] or any(last["tracking"].values())):
        raise ValueError("Previous controller changed")
    return last["fault"]


def settle_feedback(provider, cell, entry, initial, previous, receipt):
    """Finish the transport reservation only. Sensor errors must remain visible."""
    owner = owner_status.controller(provider,initial)
    if (owner.get("owner") != "registered_controller" or receipt["pid"] != owner["controller_pid"]
            or not owner["fault"] or receipt["fault"][:200] != owner["fault"]
            or receipt["adapter_serials"] != initial["pair"] or not initial["ready"]
            or receipt["manual_enable"] is not True or receipt["enabled"] is not False
            or receipt["hold_requested"] is not True or receipt["startup_reset_result"]
            or receipt["controller_running"] is not True
            or any(receipt["tracking"][k] is not False for k in ("left","right"))):
        raise ValueError("Feedback owner not verified")
    issues = sorted(receipt["feedback_errors"])
    complete = not issues and owner["joint_samples"] == 14
    result = dict(status="connected" if complete else "feedback_incomplete",
                  note="Controller connected · fault retained" if complete else "Controller connected · incomplete feedback",
                  **owner, enabled=False, previous_controller_pid=previous, controller_start_requested=True,
                  feedback_errors=issues, motion_requested=False)
    if not cell.record_manual(entry, dict(success=True,transport_connected=True,
                              feedback_complete=complete,controller_pid=receipt["pid"]), synchronous=True):
        raise ValueError("Transport reservation changed")
    return result


def reconnect(provider, cell, state, initial, guard, previous):
    """Bind the existing MAN reservation to a single inhibited controller reconnect."""
    from device_bridges.lerobot.hold_recovery import _paths, _planning
    paths = _paths(provider)
    plan = _planning(paths)
    if ((plan.ROOT.resolve(),plan.RUNTIME.resolve()) != paths
            or not hasattr(plan.Manager,"reconnect_feedback")):
        raise ValueError("Registered controller does not support feedback reconnect")
    with plan.lifecycle_lock():
        manager = plan.Manager()
        guard()
        entry = cell.reserve_link_preparation(state)
        try:
            def same_owner():
                guard()
                if provider.can_status() != initial:
                    raise ValueError("Links changed")
                offline_controller(provider,initial,previous)
            same_owner()
            if manager.owners() or not manager.container_running():
                raise ValueError("Planning session changed")
        except Exception:
            cell.record_manual(entry, {"not_dispatched":True})
            raise
        try:
            receipt = manager.reconnect_feedback(previous, same_owner)
            return settle_feedback(provider, cell, entry, initial, previous, receipt)
        except plan.rs_can.PrecheckRefused as exc:
            cell.record_manual(entry, {"not_dispatched":True})
            return dict(status="refused",not_dispatched=True,note=str(exc)[:200])
        except (RuntimeError,ValueError,OSError,KeyError) as exc:
            if getattr(manager,"reconnect_attempted",None) is False:
                cell.record_manual(entry, {"not_dispatched":True})
                return dict(status="refused",not_dispatched=True,note=str(exc)[:200])
            return dict(status="unknown",owner="unverified",note=str(exc)[:200])


async def prepare(services, state, guard, *, retire=None, feedback=None):
    c = services.controller
    provider = services._lerobot_bridge().rebot_provider
    current = await asyncio.to_thread(provider.can_status)
    if feedback is not None:
        if retire is not None or not guard:
            raise ValueError("Reconnect requires an explicit single operation")
        fault = await asyncio.to_thread(offline_controller,provider,current,feedback)
    elif current.get("ready") is True:
        return dict(ready=True, note="Registered CAN links up", loadable=False)
    from device_bridges.lerobot.owner_status import controller
    ownership = await asyncio.to_thread(controller, provider, current)
    if retire is not None:
        await asyncio.to_thread(detached,provider,current,retire)
    allowed = feedback is not None or (eligible(current) and (ownership["owner"] != "registered_controller" or retire is not None))
    note = current.get("error") or ("CAN offline" if allowed else "Check registered CAN adapters")
    if ownership["owner"] == "registered_controller":
        note = "CAN offline · registered controller still holds the link lock"
    item = dict(ready=False, loadable=allowed, note=note, **ownership)
    if not (allowed and guard and state.mode == Mode.LIVE and state.is_paused
            and state.current_experiment_spec.get("experiment_devices",{}).get("robot") == RS):
        return item
    def check():
        guard()
        plc = services._plc_bridge_service().status()
        if (state.stop_requested or state.safe_stop_requested or state.emergency_stop_requested
                or state.run_metadata.get("active_safety_sources") or plc.get("active_estop_sources")
                or plc.get("failure_code") or (plc.get("plc_layer_active") and (
                    plc.get("connection_state") != "online" or plc.get("safety_state") != "normal"
                    or plc.get("monitor_state") != "running" or plc.get("sample_age_s") is None
                    or plc["sample_age_s"] > plc["stale_after_s"]))):
            raise ValueError("Controller state changed")
        rows = provider.service_status()["services"]
        if feedback is not None and (rows["controller"]["connected"] or not rows["planning"]["connected"]
                or not rows["workcell"]["connected"] or (rows["planning"].get("lifecycle") or {}).get("phase")!="ready"):
            raise ValueError("Planning session changed")
        if (retire is not None or feedback is not None) and (rows["vision"].get("busy") is not False or not rows["vision"]["connected"]):
            raise ValueError("Vision work in progress or unknown")
        task = rows["tasks"]
        b = task["status"]["backend"]
        if (not task["connected"] or task["status"].get("active_run") or not b.get("connected")
                or b["busy"] is not False or b.get("unresolved") or b["mode"]!="planning"
                or b["environment"]!="physical"):
            raise ValueError("Active or unconfirmed motion")
    await asyncio.to_thread(check)
    ctx = c._execution_context_for_owner("manipulation_agent", Stage.MANIPULATION)
    payload = dict(profile_id=RS, run_id=state.run_id, specimen_id=state.current_experiment_spec["specimen_id"],
        status=dict(first_required="can", registered=current, robot_idle=True, experiment_paused=True,
                    operation="can_on", startup_authorized=True, preserve_owner_lock=True),
        task_instruction="Open the registered CAN pair and report the verified link state to the orchestrator.")
    if retire is not None:
        payload["status"].update(operation="retire_offline_owner_then_can_on",controller_pid=retire,
                                 links_down=True, feedback_absent=True, offline_owner_retirement_authorized=True)
        payload["task_instruction"] = "Retire the disconnected CAN owner through the planning manager, open the registered pair and report the result."
    if feedback is not None:
        payload["status"].update(first_required="controller",operation="reconnect_feedback",
            previous_controller_pid=feedback,controller_running=False,planning_connected=True,
            retained_fault=fault,manual_enable=True,auto_reset_errors=False)
        payload["task_instruction"] = "Reconnect the inactive planning controller in manual enable mode with the fault retained. Report live feedback to the orchestrator."
        item.update(note="Feedback reconnect pending",loadable=False)
    choice = await select_manipulation_tool(state.model_copy(deep=True), ctx, "prepare_rs_services", payload)
    item["decision"] = {k:choice[k] for k in ("owner","request","proposal_id","model","call_id","status",
                                     "llm_used","scope_valid","error") if k in choice}
    req = choice.get("request") or {}
    if not (choice.get("owner") == "manipulation_agent" and choice.get("status") == "accepted"
            and choice.get("llm_used") is True and choice.get("scope_valid") is True and choice.get("call_id")
            and choice.get("proposal_id") and req.get("tool")=="prepare_rs_services"
            and req.get("arguments")=={"proposal_id":choice["proposal_id"]}):
        return item
    cell = Workcell(c._deps.agent_context.paths.memory_root)
    if feedback is not None:
        result = await asyncio.to_thread(reconnect, provider, cell, state, current, check, feedback)
        await _observe_reconnected_owner(provider, result, guard)
    else:
        result = await asyncio.to_thread(apply, provider, cell, state, current, check, retire=retire)
    if retire is not None:
        item.update(previous_controller_pid=retire, controller_start_requested=False)
        if result["status"] == "connected":
            item.update(owner="free",fault="",controller_pid=None)
    item.update(result, ready=result["status"]=="connected", loadable=False)
    return item


async def _observe_reconnected_owner(provider, result, guard):
    """Take one diagnostic sample for a successful MAN reconnection, never on status polling."""
    if (result.get("status") not in {"feedback_incomplete", "connected"}
            or result.get("owner") != "registered_controller" or result.get("enabled") is not False
            or not result.get("fault") or result.get("motion_requested") is not False
            or not result.get("controller_pid") or result.get("controller_start_requested") is not True):
        return
    try:
        sample = await asyncio.to_thread(observe_motor_modes, provider, guard, expected_pid=result["controller_pid"])
        guard()
        if sample:
            result["mode_observation"] = sample
            result["note"] += owner_status.mode_note(sample)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError):
        # Preserve a confirmed connection if its optional hardware observation fails.
        return


def observe_motor_modes(provider, guard, *, expected_pid=None):
    """Explicit Prepare only. The registered, inhibited owner performs telemetry I/O."""
    import json
    import time
    from device_bridges.lerobot.hold_recovery import _paths, _planning
    guard()
    initial = owner_status.snapshot(provider)
    if expected_pid is not None and initial.get("pid") != expected_pid:
        return None
    if initial.get("feedback_modes_available") is not True:
        return None
    paths = _paths(provider)
    plan = _planning(paths)
    if (plan.ROOT.resolve(), plan.RUNTIME.resolve()) != paths:
        return None
    def verify():
        guard()
        links = provider.can_status()
        owner = owner_status.controller(provider, links)
        if (links.get("ready") is not True or links["pair"] != initial["adapter_serials"]
                or owner.get("owner") != "registered_controller" or owner.get("controller_pid") != initial["pid"]):
            raise ValueError("Feedback owner changed")
        data = owner_status.snapshot(provider)
        if (data["pid"] != initial["pid"] or data["fault"] != initial["fault"] or not data["fault"]
                or data["adapter_serials"] != initial["adapter_serials"]
                or data.get("feedback_modes_available") is not True or data["enabled"] is not False
                or not data["manual_enable"] or not data["hold_requested"] or data["commanded_velocity"]
                or data["last_submitted_arm_rad"] or data["recovery"]["busy"] or data["local_trajectory"]
                or any(data["tracking"].values()) or any(data["vr_allowed"].values())):
            raise ValueError("Feedback-only owner unavailable")
        return data
    with plan.lifecycle_lock():
        data = verify()
        since = time.time()
        import subprocess
        try:
            result = json.loads(plan.run(plan.ros_command(['/usr/bin/python3', plan.ROOT/'tools/planning_ros.py',
                                                          'feedback-modes']),timeout=32))
        except subprocess.TimeoutExpired:
            return None
        if result["success"] is not True:
            return None
        packet = json.loads(result["message"])
        data = verify()
        return owner_status.observed_modes(dict(data,last_mode_observation=packet),since=since)

async def reconcile_controller(services, state, guard):
    """Run MAN's feedback-only tool for a paused work item. No service starts or commands."""
    from agents.core.orchestrator.error_recovery import stopped
    from agents.manipulation.agent import ManipulationAgent
    from utils.utm_clear_cycle import matches

    provider = services._lerobot_bridge().rebot_provider
    spec = state.current_experiment_spec
    work = state.run_metadata.get("workcell") or {}
    def verify_run():
        guard()
        if (state.mode != Mode.LIVE or not state.is_paused or stopped(state)
                or spec.get("experiment_devices", {}).get("robot") != RS
                or not matches(state, work) or not work.get("id")):
            raise ValueError("No matching interrupted work item")

    def binding():
        verify_run()
        data = owner_status.snapshot(provider)
        links = provider.can_status()
        owner = owner_status.controller(provider, links)
        tasks = provider.service_status()["services"]["tasks"]
        console = tasks["status"]
        backend = console["backend"]
        if (not links.get("ready") or owner.get("owner") != "registered_controller"
                or owner.get("controller_pid") != data["pid"] or links["pair"] != data["adapter_serials"]
                or not data["fault"] or data["enabled"] is not False or data.get("feedback_modes_available") is not True
                or not data["manual_enable"] or not data["hold_requested"]
                or not tasks["connected"] or console.get("active_run") or not backend["connected"]
                or backend["busy"] is not False or backend["environment"] != "physical"
                or backend["mode"] != "planning" or backend["execution_recovery"]["state"] != "fault"):
            raise ValueError("No idle feedback owner")
        return dict(controller_pid=data["pid"], adapter_serials=links["pair"], fault=data["fault"],
                    incident_times={side: fault["timestamp"] for side, fault in data["first_fault_timing"].items()},
                    workcell_step=work["id"], operation=work["operation"],
                    feedback_errors=data["feedback_errors"],
                    positions={side: len(data["raw"].get(side, ())) for side in ("left", "right")})

    identity = await asyncio.to_thread(binding)
    verify_run()
    # Prepare has always collected one fresh set of mode replies. An absent converted
    # seven-joint vector cannot tell the model whether the physical bus responded.
    pid = identity["controller_pid"]
    sample = await asyncio.to_thread(observe_motor_modes, provider, verify_run, expected_pid=pid)
    verify_run()
    if not sample:
        return dict(status="feedback_unavailable", actuation_performed=False)
    if await asyncio.to_thread(binding) != identity:
        return dict(status="owner_changed", actuation_performed=False)
    # Keep the original disconnect attached to this proposal, separate from present signals.
    # A new observer still reports both previous transport errors until the drive is reset.
    status = dict(workcell_step=work["id"], operation=work["operation"], diagnostic_only=True,
                  access=dict(source="saved_run_prepare", scope="read_only", allowed=["reconcile_rs_controller"],
                              actuation_allowed=False),
                  incident=dict(latched_fault=identity["fault"], first_fault_at=identity["incident_times"]),
                  current_feedback=dict(at=sample["sampled_at"], controller_pid=pid,
                      adapters=identity["adapter_serials"], registered_links_ready=True, robot_idle=True,
                      experiment_paused=True, motor_control_enabled=False, feedback_modes_available=True,
                      mode_reports={side: dict(responses=len(sample[side]["modes"]),
                          run=sample[side]["modes"].count(2), stopped=sample[side]["modes"].count(0),
                          flags=sample[side]["flags"]) for side in ("left","right")},
                      converted_vector_available={k:n == 7 for k,n in identity["positions"].items()},
                      feedback_errors=identity["feedback_errors"]))
    verify_run()
    ctx = services.controller._execution_context_for_owner("manipulation_agent", Stage.MANIPULATION)
    tool = "reconcile_rs_controller"
    payload = dict(profile_id=RS, run_id=state.run_id, specimen_id=spec["specimen_id"],
                   task_id=tool, status=status,
                   task_instruction="Reconcile the interrupted controller with both motor banks for this saved work item.")
    choice = await select_manipulation_tool(state.model_copy(deep=True), ctx, tool, payload)
    verify_run()
    receipt = {k: choice[k] for k in ("owner", "request", "proposal_id", "model", "call_id",
               "status", "llm_used", "scope_valid", "failure_code", "offered_tools") if k in choice}
    result = dict(decision=receipt, status="review", actuation_performed=False)
    if await asyncio.to_thread(binding) != identity:
        return dict(result, status="owner_changed")
    current = await asyncio.to_thread(owner_status.snapshot, provider)
    if owner_status.observed_modes(current) != sample:
        return dict(result, status="sample_changed")
    result["mode_observation"] = sample
    request = choice.get("request") or {}
    if not (choice.get("owner") == "manipulation_agent" and choice.get("status") == "accepted"
            and choice.get("llm_used") is True and choice.get("scope_valid") is True
            and choice.get("call_id") and choice.get("proposal_id") and request.get("tool") == tool
            and request.get("arguments") == {"proposal_id": choice["proposal_id"]}):
        return result
    facts = await asyncio.to_thread(ManipulationAgent.inspect_failure,
        dict(devices=spec["experiment_devices"]), lambda: owner_status.read(provider))
    if (await asyncio.to_thread(binding) != identity or facts.get("controller_pid") != pid
            or facts.get("mode_observation") != sample or facts.get("fault") != identity["fault"]
            or not facts.get("links_ready") or facts.get("busy") is not False or facts.get("active") is not False):
        result.pop("mode_observation", None)
        return dict(result, status="owner_changed")
    verify_run()
    missing = (facts.get("handoff") or {}).get("missing_targets", [])
    running_missing = [side for side in missing if 2 in sample[side]["modes"]]
    return dict(result, status="observed", workcell_step=work["id"], facts=facts,
                running_without_target=running_missing)
