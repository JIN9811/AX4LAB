"""Discovery metadata for the existing registry. Owners still parse and execute payloads.

Model-backed handlers reuse their validation schemas. The small dictionary adapters
below describe payloads read directly by older handlers. They deliberately keep the
objects open so an owner can bind additional fields at dispatch time. Discovery
never calls a handler, creates a device, or serializes an operator's configuration.
"""

from __future__ import annotations

import re
from copy import deepcopy
from functools import lru_cache
from typing import Literal

from pydantic import TypeAdapter

from mcp_tools import lerobot_schemas as robot
from mcp_tools import schemas

_PRIVATE = {
    "password",
    "cookie",
    "output_dir",
    "secret",
    "credentials",
    "api_key",
    "authorization",
    "token",
    "token_header",
    "pairing_code",
    "internal_key",
    "connection_info",
    "private_key",
    "mimic_external_callback",
    "restore_owner_pid",
}


def _private(key):
    # Plugins can use aliases in kebab case and camel case.
    name = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", key).replace("-", "_").lower()
    return (
        name.startswith("_")
        or name in _PRIVATE
        or name.endswith(("_token", "_password", "_secret", "_api_key", "_private_key"))
    )


def _public(schema):
    """Remove private properties, including aliases in nested model schemas."""
    if isinstance(schema, list):
        return [_public(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    result = {
        key: _public(value)
        for key, value in schema.items()
        if key not in {"properties", "title", "examples"}
        and not (key == "default" and isinstance(value, (list, dict)))
    }
    if isinstance(schema.get("properties"), dict):
        fields = {
            key: _public(value)
            for key, value in schema["properties"].items()
            if not _private(key) and not (isinstance(value, dict) and value.get("writeOnly"))
        }
        result["properties"] = fields
    if isinstance(result.get("required"), list):
        result["required"] = [
            name
            for name in result["required"]
            if not _private(name) and ("properties" not in result or name in result["properties"])
        ]
    return result


@lru_cache(maxsize=64)
def _schema(annotation):
    return _public(TypeAdapter(annotation).json_schema())


def _payload(model=None, *, required=(), **fields):
    schema = _schema(model) if model else {}
    properties = {**schema.get("properties", {}), **{key: _schema(t) for key, t in fields.items()}}
    result = {**schema, "type": "object", "properties": properties}
    if required:
        result["required"] = list(required)
    return result


def _manipulation(action):
    if action in {"start", "status", "cancel"}:
        from device_bridges.lerobot.saved_runs import Binding, Research

        args = {"mtc_task": Binding, "research": Research}
        if action == "start":
            args.update(dry_run=bool, runtime_mode=str, confirm_live_execute=bool)
            required = ("mtc_task", "research", "dry_run", "runtime_mode")
        else:
            args["robot_run_id"] = str
            required = tuple(args)
        return f"{action.title()} a saved motion task at the specified revision.", _payload(
            required=required, **args
        )
    if action == "prepare_service":
        return "Prepare the service assigned to this experiment run.", _payload(
            service_id=str,
            run_id=str,
            confirm_live_execute=bool,
            required=("service_id", "run_id", "confirm_live_execute"),
        )
    if action == "service_action":
        return "Run a supported action on the selected manipulation service.", _payload(
            service_id=str,
            action=str,
            mode=Literal["planning", "simulation"],
            arm=Literal["left", "right"],
            headless=bool,
            auto_reset_errors=bool,
            grasp_backend=Literal["graspnet", "yolo_obb", "yolo_foundationpose"],
            required=("service_id", "action"),
        )
    if action == "capabilities":
        return "List supported manipulation services and actions.", _payload()
    if action == "services":
        return "Read the status of manipulation services.", _payload()


def _robot_inputs(model, *groups, **extra):
    # Session requests share ~170 optional fields across many different workflows.
    # Expose only relevant model fields while retaining an open payload contract.
    payload = _payload(model, **extra)
    common = {
        "mode",
        "runtime_mode",
        "profile_id",
        "session_id",
        "dry_run",
        "confirm_live_execute",
        "virtual_bridge_simulation",
        "observation_pipeline_id",
    }
    payload["properties"] = {
        key: spec
        for key, spec in payload["properties"].items()
        if key in common or key in extra or key.startswith(groups)
    }
    return payload


def _lerobot(name, registry):
    family, _, action = name.partition(".")
    if family == "manipulation":
        return _manipulation(action)
    method = {
        "dataset.visualize": "visualize_dataset",
        "mirror.state_probe": "mirror_joint_state_probe",
        "isaac_lab.e2e_smoke": "isaac_lab_run_e2e_smoke",
    }.get(name, name.replace(".", "_"))
    # Use class metadata only. The bridge instance belongs to the registering host.
    bridge = registry.resource("lerobot.bridge") if hasattr(registry, "resource") else None
    doc = getattr(getattr(type(bridge), method, None), "__doc__", None)
    description = doc.strip().splitlines()[0] if doc else "LeRobot " + name.replace(".", " ") + "."
    if family == "dataset_manage":
        fields = {
            "dataset_root": str,
            "namespace": str,
            "date_prefix": str,
            "mode": str,
            "runtime_mode": str,
            "profile_id": str,
        }
        if action != "list":
            fields.update(output_path=str, output_repo_id=str, overwrite=bool)
        if action == "merge":
            fields["sources"] = list[dict]
        if action in {"split", "delete"}:
            fields["source"] = dict
        if action == "split":
            fields["splits"] = list[dict]
        if action == "delete":
            fields.update(delete_episode_range=str, episodes=list[int])
        return description, _payload(**fields)
    if family == "isaac_lab":
        if action.endswith((".status", ".stop")):
            return description, _payload(job_id=str)
        return description, _payload(robot.IsaacLabSyntheticRequest)
    if name == "record.control":
        return description, _robot_inputs(robot.LeRobotRecordControlRequest, "action")
    if family in {"ports", "camera"}:
        return description, _robot_inputs(
            robot.LeRobotDevicePortRequest, "camera_", "device_role", "port"
        )
    if family == "mirror":
        return description, _robot_inputs(
            robot.LeRobotBaseRequest, "isaac_mirror_", "isaac_viewport_", attached_to_session_id=str
        )
    if name == "active_robot_cam.capture":
        return description, _robot_inputs(
            robot.LeRobotSessionRequest, "active_robot_cam_", "camera_", camera_key=str
        )
    if family in {"profiles", "policies", "find_ports"} or action in {"cancel", "status", "stop"}:
        return description, _robot_inputs(robot.LeRobotBaseRequest)
    workflow = {
        "train": (
            "policy_",
            "train_",
            "dataset_",
            "fidelity_",
            "optimizer_",
            "scheduler_",
            "eval_",
            "wandb_",
            "save_",
            "batch_size",
            "seed",
            "steps",
            "log_freq",
            "device",
            "num_workers",
            "job_name",
        ),
        "rollout": (
            "policy_",
            "rollout_",
            "plc_",
            "continuous_rollout",
            "device",
            "task_",
            "skill_",
            "observation",
        ),
        "replay": ("replay_", "episode_index"),
        "teleoperate": ("teleop_",),
        "record": (
            "record_",
            "warmup_s",
            "task_",
            "push_to_hub",
            "resume",
            "active_robot_cam_",
            "isaac_rgbd_",
            "tts_",
        ),
        "visualize": ("visualization_", "episode_ind"),
        "dataset": ("visualization_", "episode_ind", "task_instruction"),
        "wandb_local": ("wandb_",),
        "policy": ("policy_",),
        "isaac_rgbd": ("isaac_rgbd_", "episode_ind"),
    }
    if family in workflow:
        groups = workflow[family] + ("dataset_path", "dataset_root", "dataset_repo_id")
        if family in {"record", "replay", "teleoperate", "rollout"}:
            groups += (
                "fps",
                "display_data",
                "camera_",
                "num_episodes",
                "episode_s",
                "reset_s",
                "max_duration_s",
                "isaac_mirror_",
                "run_id",
                "loop_id",
                "specimen_id",
            )
        return description, _robot_inputs(robot.LeRobotSessionRequest, *groups)


def _equipment(name):
    family, _, action = name.partition(".")
    if family == "lab_bridge":
        fields = {"parameters": dict} if action == "validate_parameters" else {}
        return "Lab equipment profile " + action.replace("_", " ") + ".", _payload(
            profile_id=str, required=("profile_id",), **fields
        )
    if family == "runtime":
        fields = {"list": {"limit": int}, "get": {"execution_id": str}, "current": {}}
        return "Read equipment execution records for a profile.", _payload(
            equipment_profile_id=str, **fields.get(action, {})
        )
    if family != "pyautogui":
        return
    fields = {
        "equipment_profile_id": str,
        "bridge_id": str,
        "runtime_mode": str,
        "virtual_bridge_simulation": bool,
    }
    if action.startswith("computer_use_"):
        fields.update(
            execution_id=str,
            run_id=str,
            cycle_id=str,
            specimen_id=str,
            session_id=str,
            flow_transport_id=str,
        )
        if action == "computer_use_acquire":
            fields.update(
                policy=dict,
                program_hashes=dict,
                runtime_values=dict,
                frame_max_age_s=float,
                lease_seconds=float,
            )
        if action in {"computer_use_act", "computer_use_verify"}:
            fields.update(action_id=str, observation_id=str, action=dict, payload_sha256=str)
    else:
        extra = {
            "register_program": {"program": dict},
            "delete_program": {"program_id": str},
            "run": {
                "run_id": str,
                "sequence_id": str,
                "program_id": str,
                "specimen_id": str,
                "sequence": list[dict],
                "confirm_execute": bool,
                "experiment_spec": dict,
                "raw_data_source": str,
            },
            "qm100t_stop": {"program_id": str, "confirm_execute": bool},
            "collect_qm_raw_csv": {
                "program_id": str,
                "sequence_id": str,
                "run_id": str,
                "specimen_id": str,
                "sample_no": str,
                "test_type": str,
                "test_no": str,
                "not_before_unix": float,
                "stable_for_sec": float,
            },
            "capture_locator": {
                "program_id": str,
                "target": str,
                "name": str,
                "region": list[int],
                "confidence": float,
            },
            "screenshot": {"run_id": str, "checkpoint": str},
            "request_log": {"sequence_id": str},
            "save_utm_profile": {
                "program_id": str,
                "export_glob": str,
                "expected_export_path": str,
                "target_window": str,
                "target_window_regex": str,
                "artifact_timeout_s": float,
                "stable_for_sec": float,
                "robot_entry_clearance_mm": float,
                "locators": dict,
                "sequence": list[dict],
            },
            "save_connection": {
                "candidate_alias": str,
                "alias": str,
                "host": str,
                "port": int,
                "bridge_url": str,
                "connection_name": str,
                "platform": str,
                "select": bool,
            },
            "select_candidate": {"candidate_alias": str, "alias": str},
            "delete_candidate": {"candidate_alias": str, "alias": str},
        }
        fields.update(extra.get(action, {}))
    return "Equipment worker " + action.replace("_", " ") + ".", _payload(**fields)


def _vision(name):
    if name.startswith("utm_runtime."):
        fields = {"expected_pid": int} if name == "utm_runtime.stop" else {}
        return "UTM vision runtime " + name.split(".")[-1] + ".", _payload(
            runtime_mode=str,
            managed_only=bool,
            expected_target=str,
            prefer_virtual_bridge_in_test=bool,
            **fields,
        )
    identity = {"runtime_mode": str, "specimen_id": str, "frame_id": str, "run_id": str}
    if name == "specimen_pose_snapshot":
        return "Capture the current specimen pose.", _payload(**identity)
    if name == "specimen_pose.release":
        return "Return the specimen camera to its normal runtime owner.", _payload()
    if name == "utm_specimen_presence.capture":
        return "Observe specimen presence on the UTM platen.", _payload(
            **identity,
            purpose=str,
            session_id=str,
            loop_id=str | int,
            material=str,
            frame_attempts=int,
            frame_retry_delay_sec=float,
            min_area_px=int,
            after_timestamp=str | float,
            auto_start_runtime=bool,
            virtual_bridge_simulation=bool,
            virtual_specimen_mesh=dict,
            virtual_specimen_mesh_required=bool,
            allow_virtual_bridge_in_test=bool,
            prefer_virtual_bridge_in_test=bool,
        )
    if name == "equipment_cross_check":
        return "Compare requested equipment observations with visual evidence.", _payload(
            **identity,
            checks=list[dict],
            duration_sec=float,
            sample_interval_sec=float,
            minimum_samples=int,
            freshness_ttl_ms=int,
            auto_start_runtime=bool,
            allow_virtual_bridge_in_test=bool,
            prefer_virtual_bridge_in_test=bool,
        )


def _objective(action):
    fields = {"objective_id": str, "version": int | None}
    reference = {
        "metrics.list": {},
        "metrics.describe": {"metric_id": str},
        "compose": {"spec": dict},
        "revise": {"spec": dict},
        "validate": fields,
        "preview": dict(**fields, observations=list[dict]),
        "approve": dict(**fields, operator=str),
        "activate": dict(**fields, operator=str, run_id=str),
        "evaluate": {
            "run_id": str,
            "metrics": dict,
            "observation_id": str,
            "uncertainty": float | dict | None,
            "provenance_refs": list[str],
            "fidelity": str,
        },
        "compare": {"candidates": list[dict], "observations": list[dict]},
        "status": {"run_id": str},
    }
    if action in reference:
        return "Objective compiler " + action.replace(".", " ") + ".", _payload(**reference[action])


def _builtin(registry, name):
    family, _, action = name.partition(".")
    if family == "lerobot":
        return _lerobot(action, registry)
    if family == "equipment":
        return _equipment(action)
    if family == "vision":
        return _vision(action)
    if family == "objective":
        return _objective(action)
    if name == "experiment.evaluate":
        from experiments.schemas import ExperimentEvaluationRequest

        return "Evaluate one experiment candidate.", _payload(ExperimentEvaluationRequest)
    if name == "experiment.benchmark":
        schema = _payload(
            strategies=list[str],
            parameter_space=dict,
            request=dict,
            prior_evaluations=list[dict],
            pending_designs=list[dict],
            pending_trend=bool,
            budget=int,
            seed=int,
            acquisition=str,
            backend=str,
            bo_backend=str,
            objective=dict,
            visualization_parameter=str,
            sequential_only=bool,
            initial_design_size=int | str,
            kappa=float,
            xi=float,
            exploration_weight=float,
            exploitation_weight=float,
            num_restarts=int,
            raw_samples=int,
            optimizer_timeout_s=float,
        )
        schema["properties"]["optimization"] = _payload(
            mode=Literal["performance_only", "cost_aware"],
            print_weight=float, material_weight=float, failure_weight=float,
        )
        schema["properties"]["cost_samples"] = {
            "type": "array",
            "items": _payload(parameters=dict, print_s=float, material_g=float, failed=bool),
        }
        return "Compare candidate selection strategies.", schema
    if name == "experiment.queue.status":
        return "Inspect the device job queue.", _payload()
    if name == "printer.prepare":
        return "Prepare a specimen through the selected printer profile.", _payload(
            schemas.PrinterPrepareInput,
            printer_profile_id=str,
            run_id=str,
            cycle=int,
            health_only=bool,
            status_only=bool,
            existing_specimen=bool,
            printing_requirements=dict,
        )
    if name == "device.health":
        return "Read printer health and observed devices.", _payload(
            printer_profile_id=str, runtime_mode=str
        )
    if name == "camera.capture":
        return "Capture a camera observation.", _payload(schemas.CameraCaptureInput)
    if name == "robot.pick_place":
        return "Run the configured pick and place task.", _payload(schemas.RobotPickPlaceInput)
    if name == "utm.run_protocol":
        return "Run the configured UTM protocol.", _payload(schemas.UTMRunInput, mode=str)
    if name == "geometry.generate_metamaterial_stl":
        return "Generate specimen geometry and STL evidence.", _payload(
            geometry_request=dict,
            geometry_type=str,
            run_id=str,
            specimen_id=str,
            material=str,
            specimen_size_mm=list[float],
            wall_thickness_mm=float,
            cell_size_mm=float,
            relative_density=float,
            anisotropy_ratio=float,
            orientation_deg=float,
            defect_seed=int,
            defect_ratio=float,
            skin_thickness_mm=float,
            top_bottom_cap=bool,
            top_cap_enabled=bool,
            bottom_cap_enabled=bool,
            tpms_resolution=int,
            tpms_thickness=float,
            gyroid_parameterization=str,
        )
    if name == "geometry.check_mesh_quality":
        return "Inspect an STL against its expected geometry.", _payload(
            stl_path=str,
            geometry_request=dict,
            expected_bounding_box_mm=list[float],
        )
    if name == "geometry.check_manufacturability":
        return "Check printability and manufacturing constraints.", _payload(
            stl_path=str,
            constraints=dict,
            mesh_report=dict,
            require_printability=bool,
        )
    if name == "artifact.create_specimen_handoff":
        return "Package geometry and manufacturing evidence for the next stage.", _payload(
            run_id=str,
            experiment_id=str,
            specimen_id=str,
            experiment_spec=dict,
            next_agent=str,
            geometry_result=dict,
            mesh_result=dict,
            manufacturability_result=dict,
        )
    if name == "knowledge.sources.search":
        return "Search the scoped knowledge library.", _payload(query=str, scope=dict, top_k=int)
    if name == "knowledge.sources.read":
        return "Read a knowledge record in the selected scope.", _payload(record_id=str, scope=dict)
    if name == "pinn.health":
        return "Read model bridge health.", _payload()
    if name == "pinn.registry":
        return "List registered physics-informed models.", _payload()
    if name == "pinn.dataset.build":
        return (
            "Build a physics-informed dataset from measurement and simulation records.",
            _payload(
                dataset_id=str,
                specimen_id=str,
                utm_curve=list,
                utm_records=list,
                fea_records=list,
                metadata=dict,
            ),
        )
    if name == "pinn.train":
        return "Train a physics-informed model.", _payload(
            family=str,
            model_id=str,
            train_dataset_ids=list[str],
            metrics=dict,
            checkpoints=dict,
            runtime_training_enabled=bool,
        )
    if name == "pinn.predict":
        return "Predict the response for one specimen.", _payload(
            model_id=str,
            specimen_id=str,
            fixture_prediction_curve=list,
            fixture_uncertainty=float,
        )


def describe_tool(registry, name: str) -> dict:
    """Project the currently registered tool without storing any handler or state."""
    metadata = getattr(registry, "tool_metadata", None)
    description, schema = metadata(name) if metadata else ("", None)
    if schema is None:
        builtin = _builtin(registry, name)
        if builtin:
            summary, schema = builtin
            description = description or summary
        else:
            schema = _payload()
    elif isinstance(schema, dict):
        schema = _public(schema)
    else:
        schema = _schema(schema)
    return {"description": description or name, "inputSchema": deepcopy(schema)}
