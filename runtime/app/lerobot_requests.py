"""HTTP request models for lerobot operations."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field




class LeRobotWandBLocalApiKeyRequest(BaseModel):
    """Request body for local W&B API key storage controls."""

    api_key: str = Field(..., min_length=1)
    enabled: bool = True


class LeRobotConfigRequest(BaseModel):
    """Request body for selecting a LeRobot robot profile."""

    profile_id: str = ""
    native_settings: dict[str, Any] | None = None
    observation_pipeline_id: str = ""
    mode: Literal["live", "test", "replay", "fault-injection"] = "test"


class LeRobotAPIRequest(BaseModel):
    """Request body shared by LeRobot GUI action endpoints."""

    mode: Literal["live", "test", "replay", "fault-injection"] = "test"
    runtime_mode: Literal["live", "test", "replay", "fault-injection"] | None = None
    profile_id: str = ""
    observation_pipeline_id: str = ""
    session_id: str = ""
    replay_episode: int = Field(default=0, ge=0)
    run_id: str = ""
    loop_id: str | int = ""
    specimen_id: str = ""
    handoff_token: str = ""
    handoff_run_id: str = ""
    plc_rollout_stop_enabled: bool = False
    isaac_mirror_enabled: bool = False
    isaac_mirror_endpoint: str = "http://127.0.0.1:8766/joints"
    isaac_mirror_sample_hz: float = 15.0
    isaac_mirror_timeout_s: float = 0.5
    isaac_mirror_max_samples: int | None = None
    isaac_mirror_record_path: str = ""
    isaac_mirror_attached_to_session_id: str = ""
    isaac_mirror_receiver_launch_mode: str = "isaac_extension"
    isaac_mirror_receiver_isaac_sim_executable: str = ""
    isaac_mirror_receiver_python: str = ""
    isaac_mirror_receiver_scene: str = ""
    isaac_mirror_receiver_start_timeout_s: float | None = None
    isaac_mirror_receiver_force_restart: bool = False
    isaac_mirror_receiver_play_timeline_on_startup: bool = False
    isaac_viewport_frame_on_start: bool = True
    isaac_rgbd_render_enabled: bool = True
    isaac_rgbd_render_target_fps: float = 15.0
    isaac_rgbd_render_cameras: str = "top,front,right"
    isaac_rgbd_post_render_auto_on_record_success: bool = True
    isaac_rgbd_post_render_inline: bool = False
    isaac_rgbd_post_render_poll_timeout_s: float = 10.0
    isaac_rgbd_post_render_overwrite: bool = False
    isaac_rgbd_post_render_episode_indices: str = ""
    isaac_rgbd_post_render_execution_mode: str = "headless_preplay_replay"
    record_attempt_overwrite: bool = True
    active_robot_cam_enabled: bool = False
    active_robot_cam_record_start_enabled: bool = True
    active_robot_cam_camera_priority: str = "d405,d455f"
    active_robot_cam_primary_camera_key: str = "wrist"
    active_robot_cam_fallback_camera_key: str = "top"
    active_robot_cam_capture_pose_path: str = ""
    active_robot_cam_home_pose_path: str = ""
    active_robot_cam_resume_mode: str = "auto"
    active_robot_cam_d455f_fallback_enabled: bool = True
    active_robot_cam_trigger_on_first_action: bool = True
    task_instruction: str = "pick and place specimen"
    dataset_path: str = ""
    dataset_root: str = ""
    dataset_repo_id: str = ""
    policy_path: str = ""
    policy_repo_id: str = ""
    policy_checkpoint_path: str = ""
    policy_pretrained_path: str = ""
    policy_type: str = "act"
    output_dir: str = ""
    job_name: str = ""
    device: str = "cuda"
    seed: int | None = None
    batch_size: int = 8
    steps: int = 100000
    num_workers: int = 4
    eval_freq: int = 20000
    log_freq: int = 200
    save_freq: int = 20000
    save_checkpoint: bool = True
    eval_batch_size: int | None = None
    optimizer_type: str = ""
    optimizer_lr: float | None = None
    optimizer_weight_decay: float | None = None
    optimizer_grad_clip_norm: float | None = None
    scheduler_type: str = ""
    scheduler_warmup_steps: int | None = None
    scheduler_decay_steps: int | None = None
    scheduler_peak_lr: float | None = None
    scheduler_decay_lr: float | None = None
    policy_n_obs_steps: int | None = None
    policy_chunk_size: int | None = None
    policy_n_action_steps: int | None = None
    policy_use_amp: bool = False
    wandb_enable: bool = False
    wandb_project: str = ""
    wandb_mode: str = "disabled"
    wandb_base_url: str = ""
    wandb_local_port: int = 8081
    train_extra_args: list[str] = Field(default_factory=list)
    dataset_include_real_original: bool = True
    dataset_include_isaac_rgbd: bool = True
    dataset_include_isaac_augmentation: bool = True
    dataset_include_isaac_lab_synthetic: bool = True
    dataset_mix_real_original_weight: float = 1.0
    dataset_mix_isaac_rgbd_weight: float = 0.5
    dataset_mix_isaac_augmentation_weight: float = 0.5
    dataset_mix_isaac_lab_synthetic_weight: float = 0.5
    dataset_mix_real_original_max_samples: int | None = None
    dataset_mix_isaac_rgbd_max_samples: int | None = None
    dataset_mix_isaac_augmentation_max_samples: int | None = None
    dataset_mix_isaac_lab_synthetic_max_samples: int | None = None
    dataset_mix_seed: int = 0
    dataset_exclude_flagged_episodes: bool = True
    fidelity_weighting_enabled: bool = True
    fidelity_real_original_weight: float = 1.0
    fidelity_isaac_rgbd_weight: float = 0.5
    fidelity_isaac_augmentation_weight: float = 0.3
    fidelity_isaac_lab_synthetic_weight: float = 0.2
    fps: int | None = None
    camera_fps: int | None = None
    teleop_time_s: float | None = None
    warmup_s: float = 2.0
    episode_s: float = 5.0
    reset_s: float = 2.0
    num_episodes: int = 1
    continuous_rollout: bool = False
    rollout_action_clamp: bool = False
    rollout_linear_enabled: bool = False
    rollout_linear_hz: int = Field(default=100, ge=1, le=100)
    rollout_max_relative_target: int = 5
    rollout_shoulder_lift_backstop: bool = True
    rollout_temporal_ensemble: bool = True
    rollout_temporal_ensemble_coeff: float = 0.01
    rollout_inference_type: str = ""
    rollout_remote_endpoint_id: str = ""
    rollout_rtc_execution_horizon: int | None = None
    rollout_rtc_max_guidance_weight: float | None = None
    rollout_action_queue_size_to_get_new_actions: int | None = None
    max_duration_s: float | None = None
    policy_backend: str = "lerobot_cli"
    camera_enabled: bool = False
    display_data: bool = False
    resume: bool = False
    push_to_hub: bool = False
    tts_engine: str = ""
    recording_voice_cues: bool = False
    tts_rate: int | None = None
    tts_voice: str = ""
    confirm_live_execute: bool = False
    episode_index: int = 0
    episode_indices: str = ""
    visualization_tool: Literal["html", "rerun"] = "rerun"
    visualization_mode: Literal["local", "distant"] = "distant"
    visualization_batch_size: int = 32
    visualization_num_workers: int = 4
    visualization_save: bool = False
    visualization_output_dir: str = ""
    visualization_web_port: int = 9092
    visualization_ws_port: int = 9089
    visualization_tolerance_s: float = 1e-4
    isaac_data_augmentation_output_dir: str = ""
    isaac_data_augmentation_variants: int = 8
    isaac_data_augmentation_max_frames: int = 200
    isaac_data_augmentation_seed: int | None = 0
    isaac_data_augmentation_cameras: str = "top,front,right"
    isaac_data_augmentation_profile: Literal["conservative", "sim2real", "stress"] = "conservative"
    isaac_data_augmentation_image_enabled: bool = True
    isaac_data_augmentation_photometric_enabled: bool = True
    isaac_data_augmentation_sensor_noise_enabled: bool = True
    isaac_data_augmentation_depth_noise_enabled: bool = True
    isaac_data_augmentation_render_domain_enabled: bool = True
    isaac_data_augmentation_camera_pose_enabled: bool = True
    isaac_data_augmentation_rgb_strength: float = 1.0
    isaac_data_augmentation_depth_strength: float = 1.0
    isaac_data_augmentation_render_domain_strength: float = 1.0
    isaac_data_augmentation_camera_pose_strength: float = 1.0
    isaac_data_augmentation_preview_count: int = 20
    isaac_data_augmentation_async: bool = False
    isaac_data_augmentation_job_id: str = ""
    observation: dict[str, object] = Field(default_factory=dict)
    fault: str = ""
    dry_run: bool = True


class ManipulationAgentBridgeRequest(LeRobotAPIRequest):
    """Request body for running the actual Manipulation Agent from the LeRobot GUI."""

    manipulation_strategy: str = "pi05_lerobot_policy"
    task_id: str = "transfer_to_utm"
    skill_id: str = ""
    source_location: str = "3dp_output_area"
    target_location: str = "utm_fixture"
    specimen_result: dict[str, object] = Field(default_factory=dict)
    task_profiles: dict[str, object] = Field(default_factory=dict)


class LeRobotDatasetManageSourceRequest(BaseModel):
    """One source dataset selection for local dataset management."""

    dataset_repo_id: str = ""
    repo_id: str = ""
    dataset_path: str = ""
    episode_range: str = "all"


class LeRobotDatasetManageSplitRequest(BaseModel):
    """One named split output selection for local dataset management."""

    name: str = ""
    episode_range: str = "all"
    output_repo_id: str = ""
    output_path: str = ""
    overwrite: bool = False


class LeRobotDatasetManageRequest(BaseModel):
    """Request body for local LeRobot dataset merge/split/delete actions."""

    mode: Literal["live", "test", "replay", "fault-injection"] = "test"
    runtime_mode: Literal["live", "test", "replay", "fault-injection"] | None = None
    profile_id: str = ""
    dataset_root: str = ""
    namespace: str = "jin"
    date_prefix: str = ""
    output_repo_id: str = ""
    output_path: str = ""
    overwrite: bool = False
    sources: list[LeRobotDatasetManageSourceRequest] = Field(default_factory=list)
    source: LeRobotDatasetManageSourceRequest | None = None
    splits: list[LeRobotDatasetManageSplitRequest] = Field(default_factory=list)
    delete_episode_range: str = ""


class LeRobotRecordControlAPIRequest(BaseModel):
    """Request body for LeRobot recording controls."""

    action: Literal["stop", "retry", "next", "finish"] = "stop"
    mode: Literal["live", "test", "replay", "fault-injection"] = "test"
    runtime_mode: Literal["live", "test", "replay", "fault-injection"] | None = None
    profile_id: str = ""
    session_id: str = ""
    dry_run: bool = True


class LeRobotBrowseRequest(BaseModel):
    """Request body for local LeRobot path browsing."""

    kind: Literal["dataset", "policy", "output", "any"] = "any"
    path: str = ""
    include_files: bool = True
    select: Literal["directory", "file"] = "directory"


class LeRobotDevicePortAPIRequest(BaseModel):
    """Request body for LeRobot follower/leader/camera port setup."""

    mode: Literal["live", "test", "replay", "fault-injection"] = "test"
    runtime_mode: Literal["live", "test", "replay", "fault-injection"] | None = None
    profile_id: str = ""
    device_role: Literal["follower", "leader", "camera"] = "follower"
    port: str = ""
    camera_key: str = "top"
    camera_index: int | None = None
    camera_backend: str = "opencv"
    camera_use_depth: bool = False
    camera_fps: int | None = None
    camera_width: int = 640
    camera_height: int = 480
    confirm_live_execute: bool = False
    dry_run: bool = True


class LeRobotVisualizationFileRequest(BaseModel):
    """Request body for safe local dataset visualization file serving."""

    path: str = Field(..., min_length=1)
