"""Printer admission at the existing tool boundary, before any slice or upload."""
from __future__ import annotations

import hashlib
import json
import uuid

from experiments.device_assignment import eligible, resolve
from experiments.resource_claims import ClaimStore
from utils.printer_profile import load_print_profile, adapt_print_profile_for_provider
from .instances import LAN, adapter_for, identity, InstanceStore
from .monitoring import MqttMonitor


def snapshot(manager):
    current = manager.fleet_memory().load()
    profile, _ = manager.fleet_selection()
    if current.get("active_profile_id") and current["active_profile_id"] != profile.profile_id:
        raise ValueError("Select a registered printer")
    mode = current.get("policy", "fixed")
    ids = current.get("allowed_profile_ids", []) if mode == "auto" else [profile.profile_id]
    return {"policy": mode, "active_profile_id": profile.profile_id, "allowed_profile_ids": ids,
            "station": profile.station, "protocol": profile.protocol, "revisions": {k: revision(manager, manager.config.profile(k)) for k in ids}}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def revision(manager, profile):
    connection = adapter_for(profile.protocol)(profile.connection_memory_path).load()
    root = manager.profile_root(profile)
    files = [root / name for name in ("printer_profile.json", "bambu_autoejection.json", "bambu_material_priority.json")]
    return digest([profile.revision, profile.protocol, profile.station, profile.camera_key, profile.capabilities,
                   connection.get("serial"), connection.get("host"), connection.get("updated_at"),
                   [hashlib.sha256(f.read_bytes()).hexdigest() if f.is_file() else None for f in files]])


def resource(profile):
    raw = adapter_for(profile.protocol)(profile.connection_memory_path).load()
    return "printer:" + identity(raw.get("serial"))


def bound_manager(manager, binding):
    profile = manager.config.profile(binding["printer_profile_id"])
    if (not profile.enabled or resource(profile) != binding["resource"]
            or revision(manager, profile) != binding["revision"]):
        raise ValueError("Printer binding changed; reconcile the original device")
    return manager.for_profile(profile)


def fresh_state(status, profile):
    snapshot = status.get("mqtt_snapshot") or {}
    try:
        return bool(status.get("ok") is True and snapshot.get("ok") is True
                    and (status.get("selected_printer") or {}).get("profile_id") == profile.profile_id
                    and 0 <= float(snapshot.get("state_age_sec")) <= MqttMonitor.MAX_AGE)
    except (TypeError, ValueError):
        return False


def candidate(manager, profile, claims):
    key = resource(profile)
    scoped = manager.for_profile(profile)
    settings = adapt_print_profile_for_provider(
        load_print_profile(scoped.profile_root() / "printer_profile.json"), profile.provider)
    status = scoped.prepare({"runtime_mode": "live", "health_only": True, "force_mqtt_refresh": True})
    state = str(status.get("observed_job_state", "")).upper()
    ready = fresh_state(status, profile) and state in {"IDLE", "FINISH", "FINISHED"}
    if ready and claims and state in {"FINISH", "FINISHED"}:
        release_finished_print(scoped, status)
    return {**profile.redacted(), "revision": revision(manager, profile), "resource": key,
            "ready": ready, "claimed": claims.busy(key, profile.station) if claims else False,
            "age_sec": (status.get("mqtt_snapshot") or {}).get("state_age_sec"),
            "volume": profile.capabilities.get("build_volume_main_mm", []),
            "nozzle_diameter_mm": settings["nozzle_diameter_mm"], "preset": settings["printer_profile"],
            "material": settings["material"], "supports": profile.capabilities.get("supports", False)}


def requested_ids(payload):
    spec = payload.get("experiment_spec") or {}
    return {str(row["printer_profile_id"]) for row in (payload, spec, payload.get("print"), spec.get("print"))
            if isinstance(row, dict) and row.get("printer_profile_id")}


def requires_pickup_route(manager, selected, allowed):
    """Validate auto grouping both when saved and before using a saved selection."""
    if selected not in allowed:
        raise ValueError("Include the selected printer in the approved set")
    profiles = [manager.config.profile(key) for key in allowed]
    if any(not p.enabled or p.read_only or not p.verified or p.protocol != LAN
           or not p.station or not p.camera_key for p in profiles):
        raise ValueError("Choose enabled, verified printers with a pickup station and ActiveCam")
    stations = {p.station for p in profiles}
    if len(stations) == 1:
        if len({p.camera_key for p in profiles}) != 1:
            raise ValueError("Printers sharing a pickup station must use the same ActiveCam")
        return False
    if len(profiles) != 2 or stations != {"printer_left", "printer_right"}:
        raise ValueError("Choose a shared station or one printer per left and right pickup station")
    return True


def choose(manager, payload, claims):
    spec = payload.get("experiment_spec") or {}
    policy = spec.get("printer_selection")
    ids = requested_ids(payload)
    if not policy or len(ids) > 1:
        raise ValueError("Missing or conflicting approved printer selection")
    if policy != snapshot(manager):
        raise ValueError("Printer selection or settings changed; renew approval")
    allowed = policy.get("allowed_profile_ids", [])
    if not allowed or (ids and not ids.issubset(allowed)):
        raise ValueError("Printer is not in the approved set")
    route = spec.get("fabrication_route")
    station = policy.get("station")
    if policy["policy"] == "auto" and requires_pickup_route(manager, policy["active_profile_id"], allowed):
        if not route:
            raise ValueError("Separate pickup stations require a reviewed fabrication route")
    if route is not None:
        from experiments.workcell import ROUTES
        pin = spec.get("mtc_task") or {}
        if (not isinstance(route, dict) or not isinstance(pin, dict) or type(pin.get("revision")) is not int
                or pin["revision"] < 1 or pin.get("mode") != "planning" or pin.get("target") != "physical"):
            raise ValueError("A reviewed pickup task and revision are required")
        station = route.get("station")
        if (ids != {route.get("printer")} or not station or ROUTES.get(pin.get("task_id")) != station
                or pin != route.get("task") or not route.get("camera")
                or route["camera"] != spec.get("active_cam_camera_key")):
            raise ValueError("Inconsistent pickup route")
        device = manager.config.profile(route["printer"])
        if device.station != station or device.camera_key != route["camera"] or getattr(device, "read_only", False):
            raise ValueError("Printer does not match reviewed station and camera")
    if policy["policy"] == "auto" and not station:
        raise ValueError("Auto requires a verified pickup station")
    requirements = payload.get("printing_requirements") or spec.get("printing_requirements") or {}
    from experiments import support_free
    # The DfAM warning remains on the specimen. Only a run-bound trial
    # requests a toolpath without support material on this printer.
    support = requirements.get("support_required") or requirements.get("requires_support")
    if support_free.matches(spec) and requirements.get("support_reason") == ["downward_faces_exceed_process_angle"]:
        support = False
    needs = dict(station=station, material=spec.get("material"), preset=spec.get("printer_profile"),
                 size=spec.get("specimen_size_mm"), nozzle_diameter_mm=spec.get("nozzle_diameter_mm"),
                 requires_support=support)
    camera = next((spec[k] for k in ("active_cam_camera_key", "vision_active_camera_key",
                                    "active_robot_cam_primary_camera_key") if spec.get(k)), "wrist")
    rows = []
    for key in allowed:
        profile = manager.config.profile(key)
        if ids and key not in ids or not profile.enabled or not profile.verified:
            continue
        if not profile.station or profile.station != station or profile.camera_key != camera:
            continue
        if policy["revisions"][key] != revision(manager, profile):
            raise ValueError("Printer settings changed since approval")
        try:
            # A normal print uses the saved finish. Reject invalid settings before
            # reservation. A supplied specimen has its own reviewed lower-bed action.
            if payload.get("existing_specimen") is not True:
                manager.for_profile(profile).autoejection_config()
            rows.append(candidate(manager, profile, claims))
        except (OSError, ValueError):
            continue
    return {**resolve(policy, rows, needs), "camera_key": camera}, needs


def reserve_current(manager, action, binding):
    # Coordinate with verify/edit: a manager constructed before a concurrent
    # edit must not claim an old station or authorize a now-disabled printer.
    registry = InstanceStore(manager.memory_root, manager.config.profiles)
    with registry.locked():
        profile = manager.config.profile(binding["printer_profile_id"])
        row = registry.records().get(profile.profile_id)
        if row and row["revision"] != profile.revision:
            raise ValueError("Printer changed before reservation")
        bound_manager(manager, binding)
        return ClaimStore(manager.memory_root).reserve(action, binding)


def ready_before_effect(manager, binding):
    """Recheck the bound device, not the editor selection or a pre-slicing receipt."""
    profile = manager.fleet_selection()[0]
    if profile.profile_id != binding["printer_profile_id"]:
        return False
    observed = manager.health({"runtime_mode": "live", "force_mqtt_refresh": True})
    action = binding.get("action")
    if action:
        from experiments.specimen_queue import publication_allowed
        if not publication_allowed(manager.memory_root, action, binding["printer_profile_id"]):
            return False
    if not fresh_state(observed, profile) or revision(manager, profile) != binding["revision"]:
        return False
    if observed.get("observed_job_state") in {"IDLE", "FINISH", "FINISHED"}:
        return True
    if (not action or action.get("stage") != "manual" or action.get("operation") != "publish"
            or action.get("run_id") != "operator" or observed.get("observed_job_state") != "FAILED"):
        return False
    from .job_receipt import cleared_cancel_before_manual_publish
    return cleared_cancel_before_manual_publish(ClaimStore(manager.memory_root), binding,
                                                manager.bed_clear_status(), observed)


def manual_intent(manager, operation):
    profile, _ = manager.fleet_selection()
    if not (profile.enabled and profile.verified and profile.station and profile.camera_key):
        raise ValueError("A verified printer and pickup station are required")
    binding = dict(printer_profile_id=profile.profile_id, protocol=profile.protocol, station=profile.station,
                   resource=resource(profile), revision=revision(manager, profile))
    action = dict(run_id="operator", cycle=0, specimen_id=uuid.uuid4().hex, stage="manual",
                  operation=operation, attempt=1, digest=digest(binding))
    if operation == "publish":
        release_finished_print(manager)
    if not reserve_current(manager, action, binding)["dispatch"]:
        raise ValueError("Printer or station already assigned")
    return {**binding, "action": action}


def release_finished_print(manager, observation=None):
    """Close only a matched, finished operator print. Do not assert bed occupancy."""
    terminal = manual_terminal(manager, observation=observation, finished_print_only=True)
    if terminal:
        store, action, evidence = terminal
        store.reconcile(action, evidence)


def manual_terminal(manager, *, observation=None, finished_print_only=False):
    """Observe a terminal manual job without assuming the bed is clear."""
    store = ClaimStore(manager.memory_root)
    if not store.path.exists():
        return
    profile, _ = manager.fleet_selection()
    key = resource(profile)
    row = store.active(key)
    if not row:
        return
    parts = json.loads(row["action"])
    if parts[3] != "manual":
        return  # experiment claims require the run's own handoff evidence
    if finished_print_only and (parts[0] != "operator" or parts[4] != "publish"):
        return
    if (not row["task_id"] or row["profile_id"] != profile.profile_id
            or row["revision"] != revision(manager, profile)):
        if finished_print_only:
            return
        raise ValueError("Reconcile original manual print before marking clear")
    if observation is None:
        observation = manager.prepare({"runtime_mode": "live", "health_only": True, "force_mqtt_refresh": True})
    finished = (fresh_state(observation, profile)
                and observation.get("observed_job_state") in {"FINISH", "FINISHED", "COMPLETED"}
                and str(observation.get("observed_job_id")) == row["task_id"])
    if not finished:
        if finished_print_only:
            return
        from .job_receipt import cancelled_manual_job
        if (parts[0] != "operator" or parts[4] != "publish" or
                not cancelled_manual_job(profile.profile_id, row["task_id"], manager.bed_clear_status(), observation)):
            raise ValueError("No matching terminal manual job on this printer")
    action = dict(zip(("run_id", "cycle", "specimen_id", "stage", "operation", "attempt"), parts))
    evidence = dict(resource=key, task_id=row["task_id"], terminal=True, cleared=False,
                    outcome="finished" if finished else "cancelled")
    return store, {**action, "digest": row["digest"]}, evidence


def manual_clearance(manager):
    """Called on operator confirmation. The caller persists the bed evidence before release."""
    terminal = manual_terminal(manager)
    if terminal:
        store, action, evidence = terminal
        return store, action, {**evidence, "cleared": True}


def reconcile(manager, binding, evidence):
    if binding["printer_profile_id"] != evidence.get("printer_profile_id"):
        return {"status": "reconciliation_required", "station_released": False}
    bound_manager(manager, binding)
    return ClaimStore(manager.memory_root).reconcile(binding["action"], {**evidence, "resource": binding["resource"]})


def blocked(reason, status="blocked"):
    return dict(ok=False, status=status, failure_code="PRINTER_ASSIGNMENT_UNAVAILABLE", message=reason,
                will_publish=False, published=False, start_enabled=False)


def admission(manager, payload):
    """Called before queueing. No live claims or external I/O for a virtual request."""
    from experiments.support_free import verify_request
    verify_request(payload)
    ids = requested_ids(payload)
    if len(ids) > 1:
        raise ValueError("Conflicting printer IDs")
    if ids:
        payload["printer_profile_id"] = next(iter(ids))
    physical = (str(payload.get("runtime_mode") or manager.config.mode).lower() == "live"
                or manager._test_mode_real_transport_requested(payload))
    if not physical or payload.get("health_only") is True or payload.get("status_only") is True:
        profile, _ = manager._select_profile(payload)
        payload["printer_profile_id"] = profile.profile_id
        return "printer:" + profile.profile_id
    spec = payload.get("experiment_spec") or {}
    if spec.get("fabrication_route") is not None:
        review = spec.get("workcell_transfer_review")
        if (not isinstance(review, dict) or not payload.get("run_id") or not payload.get("specimen_id")
                or review.get("run_id") != payload["run_id"]
                or not (review.get("specimen_id") == payload["specimen_id"] == spec.get("specimen_id"))
                or not review.get("size") or review["size"] != spec.get("specimen_size_mm")
                or review.get("task") != spec.get("mtc_task")):
            raise ValueError("Review this specimen, size and pickup task before dispatch")
    claims = ClaimStore(manager.memory_root)
    binding, needs = choose(manager, payload, claims)
    if "reason" in binding:
        error = blocked(binding["reason"], "waiting")
        # Distinguish an unresolved earlier command from an offline printer.
        # Never substitute another station or retry the old request.
        policy = spec.get("printer_selection") or {}
        pinned = next(iter(ids), None) or (policy.get("active_profile_id") if policy.get("policy") == "fixed" else None)
        if pinned:
            profile = manager.config.profile(pinned)
            active = claims.active(resource(profile), profile.station)
            if active and active["status"] == "reconciliation_required":
                original = json.loads(active["action"])[0]
                error["blocking_claim"] = dict(run_id=original, station=active["station"],
                                               printer_profile_id=active["profile_id"], status=active["status"])
                error["message"] = (f"Reconcile the previous printer job for {active['station']} "
                                    f"from run {original} before retrying")
        payload["_admission_error"] = error
        return "printer:waiting"
    payload["printer_profile_id"] = binding["printer_profile_id"]
    payload["_selection"] = (binding, needs)
    return binding["resource"]


def dispatch(manager, payload):
    if "_admission_error" in payload:
        return payload["_admission_error"]
    if "_selection" not in payload:
        if (not (payload.get("health_only") is True or payload.get("status_only") is True)
                and (str(payload.get("runtime_mode") or manager.config.mode).lower() == "live"
                     or manager._test_mode_real_transport_requested(payload))):
            return blocked("Missing physical printer admission")
        return manager.prepare(payload)
    binding, needs = payload.pop("_selection")
    manager = bound_manager(manager, binding)
    if payload.get("execution_policy_mode") == "preflight_only":
        return {**manager.prepare(payload), "device_assignment": binding}
    store = ClaimStore(manager.memory_root)
    spec = payload["experiment_spec"]
    action = dict(run_id=payload["run_id"], cycle=payload.get("cycle", 0), specimen_id=payload["specimen_id"],
                  stage="spc", operation="print", attempt=1, digest=digest(spec))
    reservation = reserve_current(manager, action, binding)
    if not reservation["dispatch"]:
        return blocked("Original dispatch must be reconciled", reservation["status"])
    # Only this observation phase is guaranteed to have made no send attempt.
    try:
        profile = manager.fleet_selection()[0]
        check = candidate(manager, profile, None)
        ready = check["revision"] == binding["revision"] and eligible(check, needs)
        if ready:
            manager._dispatch_binding = {**binding, "action": action}
            # admission and choose bound this specimen, task, camera and station.
            # A standalone park has no such route. Do not read a client opt-out.
            if (payload.get("existing_specimen") is True and spec.get("existing_specimen") is True
                    and spec.get("fabrication_route") and spec.get("workcell_transfer_review")):
                manager._dispatch_binding["supplied_pickup"] = True
    except Exception as exc:
        reason = f"Printer readiness check failed before dispatch ({type(exc).__name__})"
        store.record(action, {"not_dispatched": True, "reason": reason})
        return blocked(reason, "waiting")
    if not ready:
        reason = "Printer readiness changed before dispatch"
        store.record(action, {"not_dispatched": True, "reason": reason})
        return blocked(reason, "waiting")
    try:
        result = manager.prepare(payload)
    except Exception as exc:
        store.record(action, {"reason": f"Dispatch outcome unknown ({type(exc).__name__})"})
        raise
    start = result.get("print_result") or {}
    post = start.get("post_publish_status") or {}
    refused = (start.get("status") == "blocked" and start.get("published") is False
               and start.get("will_publish") is False and not start.get("start"))
    no_send = refused or (not start and result.get("published") is False and result.get("will_publish") is False)
    # A terminal-only report is useful for review, but cannot establish a
    # running park. Keep the observed ID in the report and the claim recoverable.
    observed = payload.get("existing_specimen") is not True or post.get("status") == "running"
    receipt = {"task_id": post.get("task_id") if start.get("published") and observed else None,
               "not_dispatched": not result.get("published") and no_send}
    if (payload.get("existing_specimen") is True and start.get("published") is True
            and start.get("print_body_skipped") is True and start.get("post_print_action") == "lower_bed"
            and post.get("status") == "failed" and post.get("rejection")):
        receipt["park_rejection"] = post["rejection"]
    store.record(action, receipt)
    # DeviceJobQueue will add a local job ID even when the printer never received
    # a command. Expose this outcome only after the aborted claim is durable.
    if (receipt["not_dispatched"] is True and not start and result.get("ok") is False
            and result.get("status") == "blocked" and result.get("start_enabled") is False):
        result = {**result, "dispatch_receipt": receipt}
    return {**result, "device_assignment": {**binding, "action": action}}
