"""A reviewed workcell may retain a real, support-free print for a bed pickup.

The setting is owned by the admitted run. No experiment payload can grant an
exception to the normal slicer behaviour outside its printer call.
"""

import hmac
import secrets
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy

from experiments import removal, retained_routes
from experiments.workcell import ROUTES
from utils.printing_requirements import digest

KEY = "support_free_pickup"
_REVIEW_KEY = secrets.token_bytes(32)
_ACTIVE = ContextVar("support_free_fabrication", default=None)
REQUIRED = {"design", "specimen", "vision", "manipulation", "equipment", "analysis", "guardian"}
ERROR = "Review the support-free print, lower-bed finish and bed pickup review together"


def offer(view, target, *, manager=None):
    routes = [r for r in view.get("routes", []) if r.get("printer") == target]
    if not target or view.get("existing_specimen") or not view.get("utm") or len(routes) != 1:
        return
    if not view.get("removal") or not REQUIRED.issubset(view.get("stages", [])):
        return
    route = routes[0]
    policy = retained_routes.compatible(manager, view["routes"], target)
    view[KEY] = {"printer": target, "station": route["station"], "post_print_action": "lower_bed"}
    if policy and retained_routes.valid_pair(policy, view["routes"]):
        view[KEY][retained_routes.PAIR] = policy
        routes = sorted(view["routes"], key=lambda r: r["printer"] != target)
    view.update(routes=routes, task=route["task"])


def _binding(inputs):
    return {
        key: deepcopy(inputs.get(key))
        for key in (
            "size",
            "experiment_devices",
            "device_revision",
            "mtc_task",
            "schedule",
            "cas_scale",
            "qm100t_trial",
        )
    }


def review(view, inputs, *, paired=False):
    opt = dict(view.get(KEY) or {})
    plan = inputs.get("schedule") or {}
    routes = plan.get("routes") or []
    trial = inputs.get("qm100t_trial") or {}
    policy = opt.pop(retained_routes.PAIR, None)
    target = opt.get("printer")
    original = view.get("routes") or []
    if paired:
        if (plan.get("width") != 2 or plan.get("limit", 0) < 2
                or not policy or policy != plan.get(retained_routes.PAIR)
                or not retained_routes.valid_pair(policy, routes)
                or routes not in (original, original[::-1])):
            raise ValueError(ERROR)
        opt[retained_routes.PAIR] = policy
    elif (plan.get("width") != 1 or len(routes) != 1 or retained_routes.PAIR in plan
          or routes != [r for r in original if r.get("printer") == target]):
        raise ValueError(ERROR)
    primary = retained_routes.selected(routes, target)
    if (
        not opt
        or view.get("existing_specimen")
        or inputs.get("existing_specimen")
        or view.get("issues")
        or not REQUIRED.issubset(view.get("stages", []))
        or not view.get("pending_id")
        or not view.get("revision")
        or not inputs.get("size")
        or view.get("size") != inputs["size"]
        or view.get("devices") != inputs["experiment_devices"]
        or view.get("device_revision") != inputs["device_revision"]
        or not inputs.get("cas_scale")
        or inputs["cas_scale"] != view.get("cas_scale")
        or not trial.get("profile_id")
        or trial["profile_id"] != inputs["experiment_devices"].get("utm")
        or trial.get("confirmed") is not True
        or not plan.get("removal")
        or plan["removal"] != view.get("removal")
        or not 1 <= plan.get("limit", 0) <= 100
        or primary.get("station") != opt["station"]
        or not primary.get("camera")
        or not inputs.get("mtc_task")
        or inputs["mtc_task"] != routes[0]["task"]
        or ROUTES.get(primary["task"].get("task_id")) != opt["station"]
    ):
        raise ValueError(ERROR)
    return dict(
        **opt, revision=view["revision"], pending_id=view["pending_id"], binding=digest(_binding(inputs))
    )


def admitted(inputs, printer):
    review = inputs.get(KEY) or {}
    plan = inputs.get("schedule") or {}
    policy = review.get(retained_routes.PAIR)
    if policy or retained_routes.PAIR in plan:
        routes = plan.get("routes") or []
        valid = (plan.get("width") == 2 and plan.get("limit", 0) >= 2
                 and policy == plan.get(retained_routes.PAIR)
                 and retained_routes.valid_pair(policy, routes)
                 and review.get("printer") in policy["allowed_profile_ids"]
                 and printer in policy["allowed_profile_ids"])
    else:
        valid = review.get("printer") == printer and plan.get("width") == 1
    return bool(
        printer and valid
        and review.get("post_print_action") == "lower_bed"
        and review.get("binding") == digest(_binding(inputs))
        and not inputs.get("existing_specimen")
    )


def _seal(state, boundary, body):
    payload = digest([state.run_id, state.experiment_id, boundary["key"], body])
    return hmac.digest(_REVIEW_KEY, payload.encode(), "sha256").hex()


def reconnected(inputs, scale):
    """The recoverable serial session may change after reboot. Keep every other review field."""
    result = dict(inputs, cas_scale=deepcopy(scale))
    option = inputs.get(KEY)
    if option:
        prior = inputs["cas_scale"]
        if (
            not admitted(inputs, option["printer"])
            or not scale.get("session_id")
            or dict(prior, session_id=scale["session_id"]) != scale
        ):
            raise ValueError(ERROR)
        result[KEY] = dict(option, binding=digest(_binding(result)))
    return result


def apply_controls(spec, workcell):
    """Use only the exact dimensions whose fixture fit and QM trial were reviewed."""
    size = workcell["size"]
    result = dict(spec)
    minutes = workcell[KEY].get("max_print_time_min")
    if minutes is not None:
        from utils.printer_wait_timing import positive

        if (
            type(minutes) not in (int, float)
            or not positive(minutes)
            or spec.get("max_print_time_min", minutes) != minutes
        ):
            raise ValueError("Review the changed print time budget")
        result["max_print_time_min"] = minutes
    for section in (spec, spec.get("constraints") or {}, spec.get("manufacturing_constraints") or {}):
        print_controls(section)
        if (
            (section.get("execution_policy") or {}).get("printer") == "preflight_only"
            or (section.get("specimen_size_mm") and section["specimen_size_mm"] != size)
            or (
                section.get("max_print_time_min") is not None
                and result.get("max_print_time_min") is not None
                and section["max_print_time_min"] != result["max_print_time_min"]
            )
        ):
            raise ValueError(ERROR)
        for key in ("max_specimen_size_mm", "utm_fixture_limit_mm"):
            limit = section.get(key)
            if limit is not None and (
                not isinstance(limit, list)
                or len(limit) != 3
                or any(type(maximum) not in (int, float) or maximum < d for maximum, d in zip(limit, size))
            ):
                raise ValueError("Specimen exceeds the reviewed fixture or design envelope")
    result.setdefault("utm_fixture_limit_mm", deepcopy(size))
    result.update(print=print_controls(spec), ejection={"enabled": False, "allow_ejection": False})
    return result


def bind(state, boundary, inputs):
    if not inputs or KEY not in inputs:
        return
    review = inputs[KEY]
    if not admitted(inputs, review.get("printer")) or not boundary.get("workcell_review_required"):
        raise ValueError(ERROR)
    body = {**_binding(inputs), KEY: deepcopy(review)}
    boundary[KEY] = {"body": body, "seal": _seal(state, boundary, body)}


def _stl(spec):
    receipt = spec.get("geometry_receipt") or {}
    return (receipt.get("checks") or {}).get("stl_sha256") or (
        (receipt.get("artifacts") or {}).get("stl") or {}
    ).get("sha256")


def _verified_geometry(state, spec, *, preparing=False):
    """Admit a catalog job or a flat BO candidate published by the same Design Workspace."""
    from workspaces.design.campaign import CANDIDATE, TOKEN, is_campaign, receipt_digest

    if not is_campaign(spec):
        return bool(spec.get("geometry_request") and _stl(spec) and
                    (spec.get("geometry_result") or {}).get("stl_path"))
    token = spec.get(TOKEN)
    if not isinstance(token, str) or len(token) != 64 or token != spec.get(CANDIDATE):
        return False
    if preparing:
        # This permits only adoption via read_publication(). The printer scope
        # below still needs the verified, materialized artifact and receipt.
        return True
    receipt = spec.get("geometry_receipt") or {}
    request = receipt.get("request") or {}
    identity = receipt.get("identity") or {}
    return bool(_stl(spec) and (spec.get("geometry_result") or {}).get("stl_path")
                and receipt_digest(receipt) == token and receipt.get("final_geometry_valid") is True
                and identity.get("run_id") == state.run_id and identity.get("experiment_id") == state.experiment_id
                and request.get("geometry_id") == "gyroid" and request.get("representation") == "sheet"
                and request.get("specimen_size_mm") == spec.get("specimen_size_mm")
                and all(identity.get(k) == spec[k] for k in ("candidate_id", "specimen_id"))
                and all(request["parameters"].get(k) == spec[k] for k in ("cell_size_mm", "wall_thickness_mm")))


def adopt_campaign(state, spec, geometry):
    """Preserve wall/cell BO semantics and pin SPC to the already adopted Workspace STL."""
    from workspaces.design.campaign import is_campaign

    if not active(state) or not is_campaign(spec):
        return
    binding = dict(geometry_receipt=deepcopy(geometry.get("geometry_receipt")),
                   geometry_result={"stl_path": geometry.get("stl_path")})
    if not _verified_geometry(state, {**spec, **binding}):
        raise ValueError("The adopted geometry differs from the published BO design")
    spec.update(binding)


def validate(state, spec, target, *, preparing=False):
    from agents.equipment.qm100t_cycle import planned_trial

    try:
        boundary = state.run_metadata["orchestrator_planning_boundary"]
        approval = boundary[KEY]
        body = approval["body"]
        schedule = body["schedule"]
        route = retained_routes.selected(schedule["routes"], target)
        if retained_routes.PAIR in schedule:
            if spec.get("printer_selection") != schedule[retained_routes.PAIR]:
                raise ValueError(ERROR)
            task = route["task"]
        else:
            task = body["mtc_task"]
        request = spec["print"]
        print_controls(spec)
        budget = body[KEY].get("max_print_time_min")
        if (
            budget is not None
            and spec.get("max_print_time_min", (spec.get("constraints") or {}).get("max_print_time_min"))
            != budget
        ):
            raise ValueError(ERROR)
        transfer = spec["workcell_transfer_review"]
        if (
            not boundary.get("workcell_review_required")
            or not boundary["key"].startswith(state.run_id + ":planning-design:")
            or not hmac.compare_digest(approval["seal"], _seal(state, boundary, body))
            or not admitted(body, target)
            or spec != state.current_experiment_spec
            or not removal.authorized(state)
            or not 0 <= state.loop_count < schedule["limit"]
            or not spec["specimen_id"]
            or spec.get("existing_specimen")
            or not _verified_geometry(state, spec, preparing=preparing)
            or spec.get("printer_profile_id") != target
            or spec.get("fabrication_route") != route
            or spec.get("active_cam_camera_key") != route["camera"]
            or spec.get("mtc_task") != task
            or spec.get("experiment_devices") != body["experiment_devices"]
            or spec.get("cas_scale") != body["cas_scale"]
            or spec["specimen_size_mm"] != body["size"]
            or spec["removal"] != schedule["removal"]
            or transfer.get("size") != body["size"]
            or transfer.get("task") != task
            or transfer.get("specimen_id") != spec["specimen_id"]
            or transfer.get("run_id") != state.run_id
            or planned_trial(state, spec, body["qm100t_trial"]) != spec.get("qm100t_trial")
            or not all(
                request.get(k) is True
                for k in ("start_immediately", "physical_intent", "confirm_physical_print")
            )
            or any((spec.get("ejection") or {}).get(k) for k in ("allow_ejection", "enabled"))
            or any(
                v.get(k)
                for v in (request, spec, spec.get("ejection") or {})
                for k in (
                    "load_settings",
                    "load_filaments",
                    "extra_args",
                    "auto_orient",
                    "use_ejection_only_project_file",
                    "allow_ejection",
                    "enable_support",
                    "support_material",
                    "support_removal_verified",
                    "skip_cooldown_wait",
                    "test_mode_autofill",
                    "test_mode_llm_generated",
                    "test_printer_path",
                    "printer_test_path",
                )
            )
        ):
            raise ValueError(ERROR)
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise ValueError(ERROR) from exc


def printer_inputs(state, reviewed):
    """Resolve a paired bed only inside the sealed run, with its own pickup task."""
    boundary = state.run_metadata.get("orchestrator_planning_boundary") or {}
    approval = boundary.get(KEY) or {}
    body = approval.get("body") or {}
    plan = body.get("schedule") or {}
    if retained_routes.PAIR not in plan:
        return reviewed
    spec = state.current_experiment_spec
    target = spec.get("printer_profile_id")
    if (not reviewed or reviewed[1] != body[KEY].get("printer")
            or reviewed[2] or reviewed[3] not in ({"post_print_action": "lower_bed"},
                {"post_print_action": "lower_bed", "ejection_bed_c": 40})
            or not admitted(body, target)
            or not hmac.compare_digest(approval["seal"], _seal(state, boundary, body))
            or spec.get("fabrication_route") != retained_routes.selected(plan["routes"], target)
            or spec.get("printer_selection") != plan[retained_routes.PAIR]):
        raise ValueError(ERROR)
    # No settings or activation record from the primary target are copied.
    # Both native lower-bed finishes were included in the workcell review.
    finish = reviewed[3] if target == reviewed[1] else {"post_print_action": "lower_bed"}
    return (state.run_id, target, {}, finish)


def active(state):
    return bool((state.run_metadata.get("orchestrator_planning_boundary") or {}).get(KEY))


@contextmanager
def scope(state, reviewed):
    value = None
    if active(state):
        if not reviewed or reviewed[3].get("post_print_action") != "lower_bed":
            raise ValueError(ERROR)
        spec = state.current_experiment_spec
        validate(state, spec, reviewed[1])
        value = (digest(spec), state.run_id, state.loop_count)
    token = _ACTIVE.set(value)
    try:
        yield
    finally:
        _ACTIVE.reset(token)


def matches(spec):
    approval = _ACTIVE.get()
    return bool(approval and spec and digest(spec) == approval[0])


def print_controls(values):
    request = values.get("print") or {}
    if (
        not isinstance(request, dict)
        or request.get("start_immediately", values.get("start_immediately_live", True)) is not True
        or any(
            request.get(k, True) is not True
            for k in ("start_immediately", "physical_intent", "confirm_physical_print")
        )
        or any(
            row.get(k)
            for row in (values, request)
            for k in (
                "stop_after_start",
                "allow_ejection",
                "enable_support",
                "support_removal_verified",
                "test_mode_autofill",
                "test_mode_llm_generated",
                "test_mode_profile",
                "use_ejection_only_project_file",
                "test_printer_path",
                "printer_test_path",
            )
        )
    ):
        raise ValueError(ERROR)
    return {**request, "start_immediately": True}


def verify_request(payload):
    """Check the command before claiming a printer and again at the bridge."""
    approval = _ACTIVE.get()
    if not approval or payload.get("health_only") is True or payload.get("status_only") is True:
        return
    spec = payload.get("experiment_spec") or {}
    if (
        not matches(spec)
        or (payload.get("run_id"), payload.get("cycle")) != approval[1:]
        or payload.get("runtime_mode") != "live"
        or payload.get("specimen_id") != spec["specimen_id"]
        or payload.get("printer_profile_id") != spec["printer_profile_id"]
        or payload.get("stl_path") != spec["geometry_result"]["stl_path"]
        or (payload.get("ejection") or {}) != (spec.get("ejection") or {})
        or payload.get("print") != spec["print"]
        or payload.get("specimen_placement") != spec.get("specimen_placement")
        or not payload.get("printing_requirements")
        or payload["printing_requirements"] != spec.get("printing_requirements")
        or payload["printing_requirements"].get("geometry_sha256") != _stl(spec)
        or any(
            payload.get(k)
            for k in (
                "allow_test_printer_live",
                "allow_ejection",
                "existing_specimen",
                "load_filaments",
                "load_settings",
                "auto_orient",
                "extra_args",
                "use_ejection_only_project_file",
                "artifact_url",
                "stop_after_start",
                "support_removal_verified",
            )
        )
    ):
        raise ValueError(ERROR)


def toolpath(check, artifact, spec):
    """Inspect one complete BambuStudio plate without modifying its conservative DfAM verdict."""
    import json
    import math
    import re
    import zipfile

    from utils.printing_requirements import file_digest, normalize_printing_requirements

    req = normalize_printing_requirements(check)
    proof = req.get("slice_evidence") or {}
    checks = req.get("checks") or {}
    process = req.get("process") or {}
    risk = req.get("support_required")
    allowed = {"required_support_toolpath_missing", "support_removal_unassessed"} if risk else set()
    if (
        req["stage"] != "sliced"
        or risk is None
        or set(req["reasons"]) - allowed
        or (risk and req["support_reason"] != ["downward_faces_exceed_process_angle"])
        or req["geometry_sha256"] != _stl(spec)
        or req["build_orientation_deg"] != [0, 0, 0]
        or any(
            process.get(key) != spec.get(key) for key in ("material", "nozzle_diameter_mm", "layer_height_mm")
        )
        or (checks.get("mesh") or {}).get("ok") is not True
        or (checks.get("mesh") or {}).get("watertight") is not True
        or (checks.get("wall") or {}).get("status") != "pass"
        or proof.get("extrusion_toolpath") is not True
        or proof.get("support_toolpath") is not False
        or proof.get("simulated") is not False
        or not proof.get("generator")
        or proof.get("artifact_sha256") != file_digest(artifact)
    ):
        raise ValueError("Support-free trial differs from the approved process, mesh or toolpath")
    try:
        with zipfile.ZipFile(artifact) as z:
            names = ["Metadata/plate_1.gcode", "Metadata/project_settings.config", "Metadata/plate_1.json"]
            if (
                any(z.namelist().count(n) != 1 for n in names)
                or len([n for n in z.namelist() if n.lower().endswith(".gcode")]) != 1
                or z.getinfo(names[0]).file_size > 128 * 1024**2
                or any(z.getinfo(n).file_size > 4 * 1024**2 for n in names[1:])
            ):
                raise ValueError("Unexpected plate contents")
            cfg = json.loads(z.read(names[1]))
            meta = json.loads(z.read(names[2]))
            if (
                str(cfg.get("enable_support")) != "0"
                or cfg.get("brim_type") != "no_brim"
                or str(cfg.get("raft_layers")) != "0"
                or str(cfg.get("skirt_loops", "0")) != "0"
                or len(meta["bbox_objects"]) != 1
            ):
                raise ValueError("Require one specimen with no support, brim, skirt or raft")
            body = z.read(names[0])
        total = re.findall(rb"(?im)^; total layer number:\s*(\d+)\s*$", body)
        layers = list(re.finditer(rb"(?m)^; Z_HEIGHT:\s*([\d.]+)\s*$", body))
        if (
            len(total) != 1
            or not layers
            or len(layers) != int(total[0])
            or body.count(b"; CHANGE_LAYER") != len(layers)
            or re.search(
                rb"(?im)^;\s*(?:(?:type|feature):.*(?:support|brim|raft)|enable_support\s*=\s*(?!0\s*$)\S+)",
                body,
            )
        ):
            raise ValueError("Support or incomplete layer set in toolpath")
        extrusion = re.compile(
            rb"(?m)^G[123]\s[^;\r\n]*\b[XY][-+.\d]+[^;\r\n]*\bE\+?(?:0*\.[0-9]*[1-9]\d*|0*[1-9]\d*(?:\.\d*)?)(?=\s|;|$)"
        )
        height = 0.0
        for i, item in enumerate(layers):
            stop = layers[i + 1].start() if i + 1 < len(layers) else len(body)
            end = body.find(b"; FEATURE: Custom", item.end(), stop)
            z = float(item[1])
            if (
                not math.isfinite(z)
                or z <= height
                or not extrusion.search(body, item.end(), stop if end < 0 else end)
            ):
                raise ValueError("No extrusion evidence in layer " + str(i + 1))
            height = z
        if abs(height - float(spec["specimen_size_mm"][2])) > float(process["layer_height_mm"]) / 2 + 1e-5:
            raise ValueError("Plate height differs from the planned specimen")
        if file_digest(artifact) != proof["artifact_sha256"]:
            raise ValueError("Slice changed during inspection")
    except (zipfile.BadZipFile, OSError, KeyError, TypeError, IndexError, AttributeError) as exc:
        raise ValueError("Cannot verify the retained print") from exc
    return {
        "schema": "ax4lab.support_free_trial.v1",
        "layers": len(layers),
        "height_mm": height,
        "support": False,
        "overhang_risk": risk,
        "geometry_sha256": req["geometry_sha256"],
        "artifact_sha256": proof["artifact_sha256"],
        "process_sha256": req["process_sha256"],
    }


def duration(slicer, spec):
    """Use the selected plate's own estimate, never a candidate proxy or poll timeout."""
    from utils.printer_wait_timing import positive, sliced_duration_seconds

    seconds = sliced_duration_seconds(slicer["sliced_artifact_path"])
    maximum = spec.get("max_print_time_min", (spec.get("constraints") or {}).get("max_print_time_min"))
    if (
        (maximum is not None and (type(maximum) not in (int, float) or positive(maximum) is None or not seconds))
        or seconds != slicer.get("estimated_print_time_sec")
    ):
        raise ValueError("Review the plate estimate and requested print duration")
    return {"estimated_print_time_sec": seconds, "max_print_time_min": maximum}


def _pickup_seal(state, action, job):
    from device_bridges.printer_fleet.dispatch import digest as dispatch_digest

    boundary = state.run_metadata["orchestrator_planning_boundary"]
    return _seal(state, boundary, ["pickup", boundary.get("workcell_review_id"), state.loop_count,
                                   action, job, dispatch_digest(state.current_experiment_spec)])


def renew_pickup(state, row):
    """Bind a resumed pickup to the original SPC action without rewriting its journal."""
    from device_bridges.printer_fleet.dispatch import digest as dispatch_digest
    from experiments.transfer_mass import job_id

    if not active(state) or row["status"] == "waiting_input":
        return
    original, packet = row["spec"], row["packet"]
    current = state.current_experiment_spec
    action = packet["device_assignment"]["action"]
    scale = current["cas_scale"]
    # Only the session and the process-local removal seal can be new.
    expected = dict(original, cas_scale=dict(original["cas_scale"], session_id=scale["session_id"]),
                    removal_review=current["removal_review"])
    if (not scale["session_id"] or not job_id(packet) or not removal.authorized(state)
            or action["digest"] != dispatch_digest(original)
            or dispatch_digest(expected) != dispatch_digest(current)):
        raise ValueError("The original print and reviewed pickup no longer match")
    boundary = state.run_metadata["orchestrator_planning_boundary"]
    boundary[KEY]["pickup_resume"] = _pickup_seal(state, action, job_id(packet))


def _same_print(state, specimen, job):
    from device_bridges.printer_fleet.dispatch import digest as dispatch_digest

    action = specimen["device_assignment"]["action"]
    if action["digest"] == dispatch_digest(state.current_experiment_spec):
        return True
    approval = state.run_metadata["orchestrator_planning_boundary"][KEY]
    return hmac.compare_digest(approval.get("pickup_resume", ""), _pickup_seal(state, action, job))


def pickup_matches(state, specimen, printer, job):
    """Allow the task-owned camera only for the same printed, parked and finished job."""

    spec = state.current_experiment_spec
    result = specimen["print_result"]
    receipt = specimen["printer_completion_wait"]
    slicer = specimen.get("slicer_result") or {}
    trial = result.get("support_free_trial")
    if not active(state) and trial is None and not slicer.get("support_free_trial"):
        return True
    try:
        validate(state, spec, printer)
        validate_trial = slicer["support_free_trial"]
        upload = result["upload"]
        start = result["post_publish_status"]
        end = receipt["last_status"]
        ejection = specimen["ejection_result"]
        duration_s = trial["estimated_print_time_sec"]
        limit = spec.get("max_print_time_min", (spec.get("constraints") or {}).get("max_print_time_min"))
        return bool(
            not specimen.get("existing_specimen")
            and not receipt.get("existing_specimen")
            and not result.get("existing_specimen")
            and result.get("ok") is True
            and not result.get("failure_code")
            and result["print_body_skipped"] is False
            and result["post_print_action"] == "lower_bed"
            and result["park_z_mm"] == trial["park_z_mm"] == 256
            and start["status"] == "running"
            and not start.get("failure_code")
            and receipt.get("printer_profile_id") == printer
            and end["status"] == "complete"
            and end["job_matches_current"] is True
            and not end.get("failure_code")
            and str(end["state"]).upper() in {"FINISH", "FINISHED"}
            and job == str(start["task_id"]) == str(end["task_id"])
            and specimen.get("autoejection_completion_verified") is False
            and ejection.get("status") == "not_requested"
            and ejection.get("actuation_performed") is False
            and _same_print(state, specimen, job)
            and trial["schema"] == "ax4lab.support_free_trial.v1"
            and trial["support"] is False
            and trial["layers"] > 0
            and trial["geometry_sha256"] == _stl(spec)
            and trial["artifact_sha256"] == slicer["sha256"]
            and trial["final_sha256"] == upload["sha256"]
            and upload["ok"] is True
            and len(trial["final_sha256"]) == 64
            and all(trial[k] == v for k, v in validate_trial.items())
            and duration_s == slicer.get("estimated_print_time_sec")
            and trial["max_print_time_min"] == limit
            and (limit is None or 0 < duration_s <= limit * 60)
        )
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
        return False


def verify_finish(slicer, patch, spec, path):
    """Check the post-processor did not change the sliced print body."""
    import zipfile

    from device_bridges.printer_fleet.providers.bambu_autoejection import (
        BambuGcodeAutoejectionValidator,
    )
    from utils.printing_requirements import file_digest

    trial = slicer.get("support_free_trial") or {}
    original = slicer.get("sliced_artifact_path")
    if (
        not matches(spec)
        or not original
        or not path
        or not trial
        or trial.get("geometry_sha256") != _stl(spec)
        or trial.get("artifact_sha256") != file_digest(original)
        or trial.get("support") is not False
        or not patch.get("ok")
        or patch.get("post_print_action") != "lower_bed"
        or patch.get("park_z_mm") != 256
        or patch.get("existing_specimen")
        or patch.get("patched_sha256") != file_digest(path)
    ):
        raise ValueError("Retained plate differs from the workcell review")

    def read(p):
        with zipfile.ZipFile(p) as z:
            if z.getinfo("Metadata/plate_1.gcode").file_size > 128 * 1024**2:
                raise ValueError("Plate too large")
            return z.read("Metadata/plate_1.gcode")

    before, after = read(original), read(path)
    # BambuStudio embeds a second escaped copy of the macro in its settings comment.
    marker = b"\n;======== X2D end gcode ==========\n"
    if (
        before.count(marker) != 1
        or after.count(marker) != 1
        or before.partition(marker)[0] != after.partition(marker)[0]
        or not BambuGcodeAutoejectionValidator().validate(
            after.decode("utf-8"), post_print_action="lower_bed"
        )["ok"]
    ):
        raise ValueError("The approved print body or X2D parking sequence changed")
    return dict(trial, park_z_mm=256, final_sha256=patch["patched_sha256"])
