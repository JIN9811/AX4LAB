"""Passive, typed views of fabrication workspace settings; the GUI owns each write."""

from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
import json
import sqlite3
from threading import RLock

from agents.bo.agent import BOAgent
from app.lerobot_requests import LeRobotAPIRequest, ManipulationAgentBridgeRequest
from app.objective_requests import BOAgentRequest
from app.printer_requests import PrinterAutoejectionConfigRequest, PrinterProfileRequest
from device_bridges.printer_fleet.bridge import AutoEjectionConfig
from device_bridges.printer_fleet.dispatch import resource
from device_bridges.printer_fleet.instances import InstanceStore, LAN, adapter_for
from experiments.device_selection import execution_profile, selection
from experiments.resource_claims import ClaimStore
from orchestrator.approval_binding import fingerprint
from utils.lerobot_rollout_profile import normalize_lerobot_rollout_profile
from utils.manipulation_profile import (
    MANIPULATION_TASK_IDS, _TASK_PROFILE_KEYS, normalize_manipulation_agent_profile,
)
from utils.printer_profile import normalize_print_profile
from workspaces.settings import Observation, SettingGroup, settings_registry


PRINTER_LOCK = RLock()
ROBOT_LOCK = RLock()  # Standalone inference may initially inherit the editor task.
BO_LOCK = RLock()
SCOPES = ("workspace_default", "next_run")


class PrinterReconciliationRequired(ValueError):
    """A fresh settings ticket cannot resolve a previously sent device request."""


def _excluded(reason, names):
    return dict.fromkeys(names.split(), reason)


def _field(key, label, kind, **metadata):
    return dict(key=key, label=label, type=kind, access="review", **metadata)


def _check_existing(raw, normalized):
    """Fail closed when the normal owner loader would silently drop or reset data."""
    if isinstance(raw, dict) and isinstance(normalized, dict):
        if not raw.keys() <= normalized.keys():
            raise ValueError("Unrepresentable saved fields")
        for key, item in raw.items():
            _check_existing(item, normalized[key])
    elif raw != normalized or isinstance(raw, bool) != isinstance(normalized, bool):
        raise ValueError("Saved configuration would be normalized")


def _record(path):
    if not path.exists():
        return {}
    saved = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(saved, dict):
        raise ValueError("Invalid saved configuration")
    return saved


def _observe(target, path, values, *context):
    # Include identical replacement saves as well as changes in selection or defaults.
    revision = fingerprint([target, str(path), path.stat().st_mtime_ns if path.exists() else None,
                            values, *context])
    return Observation(target, revision, values)


_PRINT_FIELDS = (
    _field("xy_speed_scale_percent", "XY speed scale", "number", min=1, max=100, unit="%"),
    _field("preserve_purge_line", "Keep purge line", "boolean"),
    _field("slow_first_layer_enabled", "Slow first layer", "boolean"),
    _field("first_layer_speed_mm_s", "First layer speed", "number", min=3, max=60, unit="mm/s",
           visible_when={"field": "slow_first_layer_enabled", "equals": True}),
    _field("first_layer_height_mm", "First layer height", "number", min=0.02, max=1, unit="mm"),
    _field("first_layer_bed_temperature_c", "First layer bed temperature", "number",
           min=0, max=120, unit="°C"),
)
_PRINT_EXCLUDED = _excluded("Printer, slicer, material and specimen editor only", """
    material printer_model printer_profile slicer_profile_hint nozzle_diameter_mm layer_height_mm
    specimen_placement.mode specimen_placement.center_x_mm specimen_placement.center_y_mm
    bed_temperature_c storage skirt_enabled top_cap_enabled bottom_cap_enabled top_bottom_cap
    skin_thickness_mm require_flat_compression_faces test_specimen_size_mm test_unit_cell_size_mm notes
""") | _excluded("Motion, calibration and authorization controls", """
    start_point_prime_mm start_point_prime_enabled early_layer_speed_limit_enabled
    early_layer_z_speed_limit_enabled early_layer_speed_mm_s early_layer_z_speed_mm_s
    bed_leveling_enabled flow_calibration_enabled overwrite
    start_immediately_live allow_ejection
""")
_FINISH_FIELDS = (
    _field("post_print_action", "Post-print action", "enum",
           options=["default", "lower_bed", "auto_eject"]),
    _field("monitored_park", "Wait for measured bed temperature ≤ 35 °C", "boolean",
           description="The bridge resumes the X2D cooling hold before lowering the bed.",
           visible_when={"field": "post_print_action", "equals": "lower_bed"}),
    _field("ejection_bed_c", "Ejection bed temperature", "integer", min=40, max=100, step=60,
           unit="°C", description="40 or 100 only; enabling without a temperature uses 40.",
           visible_when={"field": "post_print_action", "equals": "auto_eject"}),
)
_FINISH_EXCLUDED = _excluded("Provider, verification, recovery or motion controls", """
    provider verified_routine_id pre_eject_vision_profile post_eject_vision_profile
    require_verified_routine require_pre_eject_vision require_post_eject_vision
    recovery_to_robot_pickoff fallback_to_robot_pickoff push_direction z_push_offset_mm
    push_lane_offset_mm push_speed_mm_min enable_full_bed_sweep sweep_z_mm sweep_speed_mm_min
""") | {"enabled": "Legacy mirror of the post-print action"}


def _finish_view(config):
    values = config.to_dict()
    values.pop("enabled")
    values["post_print_action"] = config.finish_action
    return values


def _validate_finish(before, values):
    action = values["post_print_action"]
    supplied = "ejection_bed_c" in before.requested
    if action != "auto_eject" and supplied:
        raise ValueError("Temperature applies only to Auto Ejection")
    if action != "lower_bed" and "monitored_park" in before.requested and values["monitored_park"]:
        raise ValueError("Measured cooling applies only to Lower Bed")
    if not supplied:
        values["ejection_bed_c"] = 40
    request = PrinterAutoejectionConfigRequest.model_validate(values, strict=True)
    config = AutoEjectionConfig.from_dict(request.model_dump())
    if not config.status_payload()["native_gcode_patch"]:
        raise ValueError("Auto Ejection requires a configured native provider")
    warnings = []
    if action == "auto_eject":
        warnings.append(f"Auto Ejection uses a {config.ejection_bed_c} °C bed target.")
    return _finish_view(config), warnings


def register_printer(app, services, save_profile, save_finish):
    def targets():
        profiles = services._printer_bridge_manager().config.profiles.values()
        return [{"id": p.profile_id, "label": p.label} for p in profiles
                if p.enabled and not p.read_only and p.protocol == LAN]

    def bound(target):
        manager = services._printer_bridge_manager()
        profile = manager.config.profiles.get(target)
        if not profile or not profile.enabled or profile.read_only or profile.protocol != LAN:
            raise ValueError("Unavailable printer")
        return manager.for_profile(profile)

    @contextmanager
    def change_guard(target):
        manager = bound(target)
        store = InstanceStore(manager.memory_root, manager.config.profiles)
        # Same lock and order as dispatch.reserve_current. Keep it through the write
        # so a manual print cannot reserve the checked revision in the meantime.
        with store.locked():
            profile = manager.config.profile(target)
            current = store.records().get(target)
            if current and current["revision"] != profile.revision:
                raise ValueError("Printer registration changed")
            claims = ClaimStore(manager.memory_root)
            if claims.path.exists():
                # Unconfigured editors have no physical resource but may share a station.
                serial = adapter_for(profile.protocol)(profile.connection_memory_path).load().get("serial")
                key = resource(profile) if serial or profile.verified else ""
                try:
                    if claims.busy(key, profile.station):
                        active = claims.active(key, profile.station)
                        if active and active["status"] == "reconciliation_required":
                            raise PrinterReconciliationRequired("Printer or pickup station has an unresolved job")
                        raise ValueError("Printer or pickup station is assigned to a job")
                except sqlite3.Error as exc:
                    raise ValueError("Printer claims unavailable") from exc
            yield

    def profile_snapshot(target):
        with PRINTER_LOCK:
            manager = bound(target)
            path = manager.profile_root() / "printer_profile.json"
            values = services._selected_print_profile(manager)
            _check_existing(_record(path), values)
            return _observe(target, path, values, manager.fleet_selection()[0].revision)

    def validate_profile(before, values):
        request = PrinterProfileRequest.model_validate(values, strict=True)
        return normalize_print_profile(request.model_dump())

    def finish_snapshot(target):
        with PRINTER_LOCK:
            manager = bound(target)
            path = manager.autoejection_memory().path
            raw = _record(path)
            config = manager.autoejection_config()
            values = _finish_view(config)
            # An inactive preset is not a request to use its stored heat on re-enable.
            if not config.enabled and "ejection_bed_c" in raw:
                values["ejection_bed_c"] = raw["ejection_bed_c"]
            _check_existing(raw, {**config.to_dict(), "ejection_bed_c": values["ejection_bed_c"],
                                  "schema": "bambu_autoejection.v1", "updated_at": raw.get("updated_at"),
                                  "runtime_paths": raw.get("runtime_paths", {})})
            return _observe(target, path, values, manager.fleet_selection()[0].revision, raw)

    registry = settings_registry(app)
    registry.register(SettingGroup(
        key="printer.profile", topic="printer", label="3DP print profile",
        route="POST /api/printer/profile", schema=PrinterProfileRequest,
        fields=_PRINT_FIELDS, excluded=_PRINT_EXCLUDED, scopes=SCOPES, consumer="specimen_agent",
        targets=targets, snapshot=profile_snapshot, readback=profile_snapshot, lock=PRINTER_LOCK,
        validate=validate_profile, change_guard=change_guard,
        commit=lambda obs, values: save_profile(bound(obs.target), PrinterProfileRequest(**values)),
    ))
    registry.register(SettingGroup(
        key="printer.autoejection", topic="printer", label="3DP post-print action",
        route="POST /api/printer/autoejection-config", schema=PrinterAutoejectionConfigRequest,
        fields=_FINISH_FIELDS, excluded=_FINISH_EXCLUDED, scopes=SCOPES, consumer="specimen_agent",
        targets=targets, snapshot=finish_snapshot, readback=finish_snapshot, lock=PRINTER_LOCK,
        validate=_validate_finish, change_guard=change_guard,
        commit=lambda obs, values: save_finish(bound(obs.target), PrinterAutoejectionConfigRequest(**values)),
    ))


_INFERENCE_FIELDS = (
    _field("rollout_inference_type", "Inference mode", "enum", options=["default", "sync", "rtc", "remote"],
           description="Default uses the policy's own inference mode. RTC requires a compatible policy."),
    _field("rollout_linear_enabled", "Linear interpolation", "boolean"),
    _field("rollout_linear_hz", "Interpolation rate", "integer", min=1, max=100, unit="Hz",
           visible_when={"field": "rollout_linear_enabled", "equals": True}),
)

# The settings endpoints share the large LeRobot action request. Do not silently
# exempt future controls added to it, even if they are currently GUI-only.
_ROBOT_EXCLUDED = _excluded("Outside inference settings: jobs, policy, data or safety controls", """
    rollout_remote_endpoint_id
    mode runtime_mode profile_id observation_pipeline_id session_id replay_episode run_id loop_id
    specimen_id handoff_token handoff_run_id plc_rollout_stop_enabled isaac_mirror_enabled
    isaac_mirror_endpoint isaac_mirror_sample_hz isaac_mirror_timeout_s isaac_mirror_max_samples
    isaac_mirror_record_path isaac_mirror_attached_to_session_id isaac_mirror_receiver_launch_mode
    isaac_mirror_receiver_isaac_sim_executable isaac_mirror_receiver_python
    isaac_mirror_receiver_scene isaac_mirror_receiver_start_timeout_s
    isaac_mirror_receiver_force_restart isaac_mirror_receiver_play_timeline_on_startup
    isaac_viewport_frame_on_start isaac_rgbd_render_enabled isaac_rgbd_render_target_fps
    isaac_rgbd_render_cameras isaac_rgbd_post_render_auto_on_record_success
    isaac_rgbd_post_render_inline isaac_rgbd_post_render_poll_timeout_s
    isaac_rgbd_post_render_overwrite isaac_rgbd_post_render_episode_indices
    isaac_rgbd_post_render_execution_mode record_attempt_overwrite active_robot_cam_enabled
    active_robot_cam_record_start_enabled active_robot_cam_camera_priority
    active_robot_cam_primary_camera_key active_robot_cam_fallback_camera_key
    active_robot_cam_capture_pose_path active_robot_cam_home_pose_path active_robot_cam_resume_mode
    active_robot_cam_d455f_fallback_enabled active_robot_cam_trigger_on_first_action
    task_instruction dataset_path dataset_root dataset_repo_id policy_path policy_repo_id
    policy_checkpoint_path policy_pretrained_path policy_type output_dir job_name device seed
    batch_size steps num_workers eval_freq log_freq save_freq save_checkpoint eval_batch_size
    optimizer_type optimizer_lr optimizer_weight_decay optimizer_grad_clip_norm scheduler_type
    scheduler_warmup_steps scheduler_decay_steps scheduler_peak_lr scheduler_decay_lr
    policy_n_obs_steps policy_chunk_size policy_n_action_steps policy_use_amp wandb_enable
    wandb_project wandb_mode wandb_base_url wandb_local_port train_extra_args
    dataset_include_real_original dataset_include_isaac_rgbd dataset_include_isaac_augmentation
    dataset_include_isaac_lab_synthetic dataset_mix_real_original_weight
    dataset_mix_isaac_rgbd_weight dataset_mix_isaac_augmentation_weight
    dataset_mix_isaac_lab_synthetic_weight dataset_mix_real_original_max_samples
    dataset_mix_isaac_rgbd_max_samples dataset_mix_isaac_augmentation_max_samples
    dataset_mix_isaac_lab_synthetic_max_samples dataset_mix_seed dataset_exclude_flagged_episodes
    fidelity_weighting_enabled fidelity_real_original_weight fidelity_isaac_rgbd_weight
    fidelity_isaac_augmentation_weight fidelity_isaac_lab_synthetic_weight fps camera_fps
    teleop_time_s warmup_s episode_s reset_s num_episodes continuous_rollout rollout_action_clamp
    rollout_max_relative_target rollout_shoulder_lift_backstop rollout_temporal_ensemble
    rollout_temporal_ensemble_coeff rollout_rtc_execution_horizon rollout_rtc_max_guidance_weight
    rollout_action_queue_size_to_get_new_actions max_duration_s policy_backend camera_enabled
    display_data resume push_to_hub tts_engine tts_rate tts_voice confirm_live_execute episode_index
    episode_indices visualization_tool visualization_mode visualization_batch_size
    visualization_num_workers visualization_save visualization_output_dir visualization_web_port
    visualization_ws_port visualization_tolerance_s isaac_data_augmentation_output_dir
    isaac_data_augmentation_variants isaac_data_augmentation_max_frames isaac_data_augmentation_seed
    isaac_data_augmentation_cameras isaac_data_augmentation_profile
    isaac_data_augmentation_image_enabled isaac_data_augmentation_photometric_enabled
    isaac_data_augmentation_sensor_noise_enabled isaac_data_augmentation_depth_noise_enabled
    isaac_data_augmentation_render_domain_enabled isaac_data_augmentation_camera_pose_enabled
    isaac_data_augmentation_rgb_strength isaac_data_augmentation_depth_strength
    isaac_data_augmentation_render_domain_strength isaac_data_augmentation_camera_pose_strength
    isaac_data_augmentation_preview_count isaac_data_augmentation_async
    isaac_data_augmentation_job_id observation fault dry_run
""")
_AGENT_EXCLUDED = _ROBOT_EXCLUDED | _excluded("Task and run identity", """
    manipulation_strategy task_id skill_id source_location target_location specimen_result
""") | {
    f"task_profiles.{key}": "Task settings; only the targeted inference fields are projected"
    for key in """
        manipulation_strategy policy_type policy_path policy_checkpoint_path policy_repo_id
        dataset_root dataset_repo_id task_id skill_id source_location target_location task_instruction
        policy_backend continuous_rollout rollout_action_clamp rollout_linear_enabled rollout_linear_hz
        rollout_max_relative_target rollout_shoulder_lift_backstop rollout_temporal_ensemble
        rollout_temporal_ensemble_coeff rollout_inference_type rollout_remote_endpoint_id rollout_rtc_execution_horizon
        rollout_rtc_max_guidance_weight rollout_action_queue_size_to_get_new_actions max_duration_s observation
    """.split()
}


def _inference_view(profile, task=None):
    values = deepcopy(profile)
    if task:
        # Represent the selected task's editable values exactly once. The editor
        # mirror is regenerated from the editor task, never the Chat selection.
        for field in _INFERENCE_FIELDS:
            key = field["key"]
            values[key] = values["task_profiles"][task].pop(key)
    values["rollout_inference_type"] = values["rollout_inference_type"] or "default"
    return values


def _inference_request(values, task=None):
    profile = deepcopy(values)
    if profile["rollout_inference_type"] == "default":
        profile["rollout_inference_type"] = ""
    if task:
        row = profile["task_profiles"][task]
        if row["manipulation_strategy"] == "fixed_kinematic":
            raise ValueError("This task does not use policy inference")
        for field in _INFERENCE_FIELDS:
            key = field["key"]
            row[key] = profile[key]
            profile[key] = profile["task_profiles"][profile["task_id"]][key]
    else:
        row = profile
    if row["rollout_inference_type"] == "rtc" and row["policy_type"] not in {"smolvla", "pi0", "pi05", "pi0fast"}:
        raise ValueError("Policy does not support RTC")
    if row["rollout_inference_type"] == "remote" and (
        row["policy_type"] != "smolvla" or not row.get("rollout_remote_endpoint_id")
    ):
        raise ValueError("Select a remote SmolVLA deployment in LeRobot first")
    model = ManipulationAgentBridgeRequest if task else LeRobotAPIRequest
    return model.model_validate(profile, strict=True)


def register_rollout(app, services, load, convert, save):
    def targets():
        profile_id = load()["profile_id"]
        return [{"id": profile_id, "label": f"Standalone Inference · {profile_id}"}]

    def snapshot(target):
        with ROBOT_LOCK:
            root = services.RUNTIME_PATHS.memory_root
            path = root / "lerobot_rollout_profile.json"
            profile = load()
            if profile["profile_id"] != target:
                raise ValueError("Standalone profile changed")
            _check_existing(_record(path), profile)
            # Until the first standalone save, the editor task owns these defaults.
            source = path if path.exists() else root / "manipulation_agent_bridge.json"
            return _observe(target, source, _inference_view(profile), _record(source))

    def validate(before, values):
        request = _inference_request(values)
        warnings = []
        if not (services.RUNTIME_PATHS.memory_root / "lerobot_rollout_profile.json").exists():
            warnings.append("Creates standalone defaults from the current Manipulation editor task.")
        return _inference_view(normalize_lerobot_rollout_profile(convert(request))), warnings

    settings_registry(app).register(SettingGroup(
        key="lerobot.rollout", topic="lerobot", label="Standalone Inference",
        route="POST /api/lerobot/rollout/config", schema=LeRobotAPIRequest,
        fields=_INFERENCE_FIELDS, excluded=_ROBOT_EXCLUDED, scopes=("workspace_default",),
        standalone_reason="Standalone rollout is not an experiment task.",
        targets=targets, snapshot=snapshot, readback=snapshot, lock=ROBOT_LOCK,
        validate=validate, commit=lambda obs, values: save(_inference_request(values)),
    ))


def register_manipulation(app, services, load, convert, save):
    def targets():
        editor = load()
        return [{"id": task, "label": f"{editor['profile_id']} · {task}"}
                for task in MANIPULATION_TASK_IDS if task in editor["task_profiles"]]

    def snapshot(target):
        with ROBOT_LOCK:
            root = services.RUNTIME_PATHS.memory_root
            path = root / "manipulation_agent_bridge.json"
            editor = load()
            _check_existing(_record(path), editor)
            return _observe(target, path, _inference_view(editor, target), selection(root))

    def validate(before, values):
        request = _inference_request(values, before.target)
        editor = normalize_manipulation_agent_profile(convert(request))
        prefs = selection(services.RUNTIME_PATHS.memory_root)
        effective = execution_profile(editor, prefs)
        warnings = []
        if (before.target not in effective["task_profiles"]
                or prefs.get("robot", editor["profile_id"]) != editor["profile_id"]):
            warnings.append("Editor settings only: this policy is not the selected experiment robot.")
        return _inference_view(editor, before.target), warnings

    settings_registry(app).register(SettingGroup(
        key="lerobot.manipulation", topic="lerobot", label="Manipulation Agent editor",
        route="POST /api/lerobot/manipulation-agent/config", schema=ManipulationAgentBridgeRequest,
        fields=_INFERENCE_FIELDS, excluded=_AGENT_EXCLUDED, nested={"task_profiles": _TASK_PROFILE_KEYS},
        scopes=SCOPES, consumer="manipulation_agent", targets=targets,
        snapshot=snapshot, readback=snapshot, lock=ROBOT_LOCK, validate=validate,
        commit=lambda obs, values: save(_inference_request(values, obs.target)),
    ))


_CAMPAIGN_FIELDS = (
    _field("strategy", "Campaign strategy", "enum", options=[
        "bo", "mbo", "random", "grid", "llm_warmstart", "llm_preference_bo",
        "safe_constrained_bo", "multi_objective_pareto",
    ]),
    _field("acquisition", "Acquisition", "enum", options=list(BOAgent.SUPPORTED_ACQUISITIONS)),
    {"key": "initial_sampler", "label": "Initial sampler", "type": "enum",
     "access": "read_only", "options": ["latin_hypercube"],
     "description": "The campaign owner supports only Latin Hypercube sampling."},
)
_CAMPAIGN_EXCLUDED = _excluded("Advanced campaign controls and experiment inputs", """
    strategy_control budget random_seed kappa xi exploration_weight exploitation_weight
    llm_preference_enabled llm_candidate_weight top_k bo_backend initial_design_size
    num_restarts raw_samples optimizer_timeout_s parameter_space objective mode
""") | _excluded("Standalone study, not a saved campaign option", """
    multi_fidelity_study llambo_study.metric llambo_study.unit llambo_study.source
    llambo_study.provider llambo_study.description llambo_study.direction llambo_study.budget
    llambo_study.parameter_space llambo_study.observations
""")


def register_bo(app, services, load, normalize, save):
    def campaign(values):
        if (values.get("strategy") in ("llambo", "multi_fidelity_bo")
                or values.get("llambo_study") is not None or values.get("multi_fidelity_study") is not None):
            raise ValueError("Standalone studies cannot be saved as campaigns")
        return BOAgentRequest.model_validate(values, strict=True)

    def snapshot(target):
        with BO_LOCK:
            path = services.BO_WORKSPACE_SETTINGS_PATH
            raw = load()
            values, _ = normalize(campaign({**BOAgent.defaults(), **raw}))
            _check_existing(_record(path), values)
            # This output-only alias is regenerated by the owner from strategy.
            values.pop("benchmark_strategy")
            return _observe(target, path, values)

    def validate(before, values):
        normalized, warnings = normalize(campaign(values))
        benchmark = normalized.pop("benchmark_strategy")
        if before.values["strategy"] != normalized["strategy"] and benchmark != normalized["strategy"]:
            warnings.append(f"Benchmark strategy: {benchmark}")
        return normalized, warnings

    settings_registry(app).register(SettingGroup(
        key="bo", topic="bo", label="BO campaign", route="POST /api/bo/config",
        schema=BOAgentRequest, fields=_CAMPAIGN_FIELDS, excluded=_CAMPAIGN_EXCLUDED,
        scopes=SCOPES, consumer="bo_agent", lock=BO_LOCK,
        targets=lambda: [{"id": "campaign", "label": "BO workspace campaign"}],
        snapshot=snapshot, readback=snapshot, validate=validate,
        commit=lambda obs, values: save(campaign(values)),
    ))
