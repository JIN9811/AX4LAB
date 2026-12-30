"""Lerobot: AX4LAB web interface."""

from __future__ import annotations

from uuid import uuid4

from fastapi import FastAPI, HTTPException
from device_bridges.lerobot.remote_inference import InferenceEndpoint, load_endpoints, resolve_endpoint, save_endpoints
from utils.lerobot_rollout_profile import load_lerobot_rollout_profile, save_lerobot_rollout_profile
from utils.manipulation_profile import load_manipulation_agent_profile
from utils.operator_teleop_handoff import OperatorTeleopHandoffError
from app.settings_fabrication import ROBOT_LOCK, register_rollout
from app.lerobot_requests import (
    LeRobotWandBLocalApiKeyRequest,
    LeRobotAPIRequest,
    ManipulationAgentBridgeRequest,
    LeRobotRecordControlAPIRequest,
)


def validate_inference_target(req: LeRobotAPIRequest, paths) -> None:
    if req.rollout_inference_type.strip().lower() == "remote":
        try:
            resolve_endpoint(paths.memory_root, req.rollout_remote_endpoint_id, req.profile_id, req.policy_type)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc


def _rollout_profile_from_request(req: LeRobotAPIRequest) -> dict[str, object]:
    """Convert a standalone rollout request to persisted GUI defaults."""
    policy_path = req.policy_path or req.policy_checkpoint_path
    return {
        "profile_id": req.profile_id,
        "observation_pipeline_id": req.observation_pipeline_id,
        "policy_type": req.policy_type,
        "policy_path": policy_path,
        "policy_checkpoint_path": req.policy_checkpoint_path or policy_path,
        "policy_repo_id": req.policy_repo_id,
        "task_instruction": req.task_instruction,
        "continuous_rollout": req.continuous_rollout,
        "max_duration_s": req.max_duration_s,
        "rollout_action_clamp": req.rollout_action_clamp,
        "rollout_linear_enabled": req.rollout_linear_enabled,
        "rollout_linear_hz": req.rollout_linear_hz,
        "rollout_max_relative_target": req.rollout_max_relative_target,
        "rollout_shoulder_lift_backstop": req.rollout_shoulder_lift_backstop,
        "rollout_temporal_ensemble": req.rollout_temporal_ensemble,
        "rollout_temporal_ensemble_coeff": req.rollout_temporal_ensemble_coeff,
        "rollout_inference_type": req.rollout_inference_type,
        "rollout_remote_endpoint_id": req.rollout_remote_endpoint_id,
        "rollout_rtc_execution_horizon": req.rollout_rtc_execution_horizon,
        "rollout_rtc_max_guidance_weight": req.rollout_rtc_max_guidance_weight,
        "rollout_action_queue_size_to_get_new_actions": req.rollout_action_queue_size_to_get_new_actions,
        "observation": req.observation,
    }


def _manipulation_profile_from_request(req: ManipulationAgentBridgeRequest) -> dict[str, object]:
    """Convert GUI/API request to persisted Manipulation Agent profile keys."""
    policy_path = req.policy_path or req.policy_checkpoint_path
    return {
        "manipulation_strategy": req.manipulation_strategy,
        "policy_type": req.policy_type,
        "policy_path": policy_path,
        "policy_checkpoint_path": req.policy_checkpoint_path,
        "policy_repo_id": req.policy_repo_id,
        "profile_id": req.profile_id,
        "observation_pipeline_id": req.observation_pipeline_id,
        "dataset_repo_id": req.dataset_repo_id,
        "dataset_root": req.dataset_root,
        "task_id": req.task_id or req.skill_id,
        "skill_id": req.skill_id or req.task_id,
        "task_instruction": req.task_instruction,
        "source_location": req.source_location,
        "target_location": req.target_location,
        "policy_backend": req.policy_backend,
        "device": req.device,
        "fps": req.fps,
        "camera_fps": req.camera_fps,
        "camera_enabled": req.camera_enabled,
        "display_data": req.display_data,
        "continuous_rollout": req.continuous_rollout,
        "rollout_action_clamp": req.rollout_action_clamp,
        "rollout_linear_enabled": req.rollout_linear_enabled,
        "rollout_linear_hz": req.rollout_linear_hz,
        "rollout_max_relative_target": req.rollout_max_relative_target,
        "rollout_shoulder_lift_backstop": req.rollout_shoulder_lift_backstop,
        "rollout_temporal_ensemble": req.rollout_temporal_ensemble,
        "rollout_temporal_ensemble_coeff": req.rollout_temporal_ensemble_coeff,
        "rollout_inference_type": req.rollout_inference_type,
        "rollout_remote_endpoint_id": req.rollout_remote_endpoint_id,
        "rollout_rtc_execution_horizon": req.rollout_rtc_execution_horizon,
        "rollout_rtc_max_guidance_weight": req.rollout_rtc_max_guidance_weight,
        "rollout_action_queue_size_to_get_new_actions": req.rollout_action_queue_size_to_get_new_actions,
        "max_duration_s": req.max_duration_s,
        "observation": req.observation,
        "task_profiles": req.task_profiles,
    }


def _manipulation_spec_from_request(req: ManipulationAgentBridgeRequest) -> dict[str, object]:
    """Convert GUI/API request to ManipulationAgent current_experiment_spec keys."""
    profile = _manipulation_profile_from_request(req)
    policy_path = str(profile.get("policy_path") or "")
    return {
        "manipulation_strategy": profile.get("manipulation_strategy"),
        "lerobot_profile_id": profile.get("profile_id"),
        "robot_profile_id": profile.get("profile_id"),
        "observation_pipeline_id": profile.get("observation_pipeline_id"),
        "lerobot_observation_pipeline_id": profile.get("observation_pipeline_id"),
        "lerobot_policy_type": profile.get("policy_type"),
        "policy_type": profile.get("policy_type"),
        "lerobot_policy_path": policy_path,
        "policy_path": policy_path,
        "lerobot_policy_checkpoint_path": profile.get("policy_checkpoint_path"),
        "policy_checkpoint_path": profile.get("policy_checkpoint_path"),
        "lerobot_policy_repo_id": profile.get("policy_repo_id"),
        "policy_repo_id": profile.get("policy_repo_id"),
        "lerobot_rollout_dataset_repo_id": profile.get("dataset_repo_id"),
        "dataset_repo_id": profile.get("dataset_repo_id"),
        "lerobot_dataset_root": profile.get("dataset_root"),
        "dataset_root": profile.get("dataset_root"),
        "manipulation_task_id": profile.get("task_id"),
        "task_id": profile.get("task_id"),
        "skill_id": profile.get("skill_id"),
        "task_instruction": profile.get("task_instruction"),
        "source_location": profile.get("source_location"),
        "target_location": profile.get("target_location"),
        "policy_backend": profile.get("policy_backend"),
        "lerobot_device": profile.get("device"),
        "device": profile.get("device"),
        "fps": profile.get("fps"),
        "camera_fps": profile.get("camera_fps"),
        "camera_enabled": profile.get("camera_enabled"),
        "display_data": profile.get("display_data"),
        "confirm_live_execute": req.confirm_live_execute,
        "plc_rollout_stop_enabled": req.plc_rollout_stop_enabled,
        "rollout_episode_s": req.episode_s,
        "rollout_num_episodes": req.num_episodes,
        "continuous_rollout": profile.get("continuous_rollout"),
        "rollout_action_clamp": profile.get("rollout_action_clamp"),
        "rollout_linear_enabled": profile.get("rollout_linear_enabled", False),
        "rollout_linear_hz": profile.get("rollout_linear_hz", 100),
        "rollout_max_relative_target": profile.get("rollout_max_relative_target"),
        "rollout_shoulder_lift_backstop": profile.get("rollout_shoulder_lift_backstop"),
        "rollout_temporal_ensemble": profile.get("rollout_temporal_ensemble"),
        "rollout_temporal_ensemble_coeff": profile.get("rollout_temporal_ensemble_coeff"),
        "rollout_inference_type": profile.get("rollout_inference_type"),
        "rollout_remote_endpoint_id": profile.get("rollout_remote_endpoint_id"),
        "rollout_rtc_execution_horizon": profile.get("rollout_rtc_execution_horizon"),
        "rollout_rtc_max_guidance_weight": profile.get("rollout_rtc_max_guidance_weight"),
        "rollout_action_queue_size_to_get_new_actions": profile.get("rollout_action_queue_size_to_get_new_actions"),
        "max_duration_s": profile.get("max_duration_s"),
    }


def install_lerobot(app: FastAPI, services):
    def endpoints():
        try:
            return load_endpoints(services.RUNTIME_PATHS.memory_root)
        except ValueError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.get("/api/lerobot/remote-endpoints")
    def list_remote_endpoints():
        from scripts.lerobot_gpu_transfer import workers
        entries = endpoints()
        managed = workers(services.RUNTIME_PATHS.memory_root)
        return {"ok": True, "endpoints": entries,
                "managed": [key for key in entries if key in managed and not entries[key].deployment]}

    @app.post("/api/lerobot/remote-endpoints")
    def add_remote_endpoint(req: InferenceEndpoint):
        with ROBOT_LOCK:
            entries = endpoints()
            if any(item.name.casefold() == req.name.casefold() for item in entries.values()):
                raise HTTPException(409, "Endpoint name already exists")
            key = uuid4().hex
            entries[key] = req
            save_endpoints(services.RUNTIME_PATHS.memory_root, entries)
            return {"ok": True, "id": key, "endpoints": entries}

    @app.delete("/api/lerobot/remote-endpoints/{key}")
    def remove_remote_endpoint(key: str):
        with ROBOT_LOCK:
            entries = endpoints()
            if key not in entries:
                raise HTTPException(404, "Endpoint not found")
            saved = load_manipulation_agent_profile(paths=services.RUNTIME_PATHS)
            profiles = [load_lerobot_rollout_profile(paths=services.RUNTIME_PATHS), *saved["task_profiles"].values()]
            if any(row.get("rollout_inference_type") == "remote" and
                   row.get("rollout_remote_endpoint_id") == key for row in profiles):
                raise HTTPException(409, "In use. Save a different target in Rollout or Manipulation first.")
            del entries[key]
            save_endpoints(services.RUNTIME_PATHS.memory_root, entries)
            return {"ok": True, "endpoints": entries}

    @app.post("/api/lerobot/remote-endpoints/{key}/check")
    def check_remote_endpoint(key: str):
        entry = endpoints().get(key)
        if entry is None:
            raise HTTPException(404, "Endpoint not found")
        return services._lerobot_bridge().check_remote_endpoint(entry)

    @app.post("/api/lerobot/teleoperate/start")
    async def post_lerobot_teleoperate_start(req: LeRobotAPIRequest) -> dict[str, object]:
        """Start LeRobot teleoperation."""
        result = await services._call_lerobot_backend_tool("lerobot.teleoperate.start", req.model_dump())
        if (req.handoff_token or req.handoff_run_id) and result.get("ok"):
            if not req.handoff_token or not req.handoff_run_id or not result.get("session_id"):
                raise HTTPException(status_code=409, detail="TELEOP_HANDOFF_BINDING_INVALID")
            try:
                services.controller.bind_teleop_handoff_session(
                    run_id=req.handoff_run_id,
                    handoff_token=req.handoff_token,
                    teleop_session_id=str(result["session_id"]),
                )
            except OperatorTeleopHandoffError as exc:
                await services._call_lerobot_backend_tool(
                    "lerobot.teleoperate.stop",
                    {"mode": req.mode, "runtime_mode": req.runtime_mode, "session_id": result.get("session_id")},
                )
                raise HTTPException(status_code=409, detail=str(exc)) from exc
        return result

    @app.post("/api/lerobot/teleoperate/stop")
    async def post_lerobot_teleoperate_stop(req: LeRobotAPIRequest) -> dict[str, object]:
        """Stop LeRobot teleoperation."""
        return await services._call_lerobot_backend_tool("lerobot.teleoperate.stop", req.model_dump())

    @app.post("/api/lerobot/teleoperate/status")
    async def post_lerobot_teleoperate_status(req: LeRobotAPIRequest) -> dict[str, object]:
        """Return LeRobot teleoperation status."""
        return await services._call_lerobot_backend_tool("lerobot.teleoperate.status", req.model_dump(), publish=False)

    @app.post("/api/lerobot/record/start")
    async def post_lerobot_record_start(req: LeRobotAPIRequest) -> dict[str, object]:
        """Start LeRobot dataset recording."""
        return await services._call_lerobot_backend_tool("lerobot.record.start", req.model_dump())

    @app.post("/api/lerobot/replay/start")
    async def post_lerobot_replay_start(req: LeRobotAPIRequest) -> dict[str, object]:
        """Start a managed local episode replay, never a policy fallback."""
        return await services._call_lerobot_backend_tool("lerobot.replay.start", req.model_dump())

    @app.post("/api/lerobot/replay/status")
    async def post_lerobot_replay_status(req: LeRobotAPIRequest) -> dict[str, object]:
        return await services._call_lerobot_backend_tool("lerobot.replay.status", req.model_dump(), publish=False)

    @app.post("/api/lerobot/replay/stop")
    async def post_lerobot_replay_stop(req: LeRobotAPIRequest) -> dict[str, object]:
        return await services._call_lerobot_backend_tool("lerobot.replay.stop", req.model_dump())

    @app.post("/api/lerobot/record/control")
    async def post_lerobot_record_control(req: LeRobotRecordControlAPIRequest) -> dict[str, object]:
        """Apply a LeRobot recording control action."""
        return await services._call_lerobot_backend_tool("lerobot.record.control", req.model_dump())

    @app.post("/api/lerobot/record/status")
    async def post_lerobot_record_status(req: LeRobotAPIRequest) -> dict[str, object]:
        """Return LeRobot recording status."""
        return await services._call_lerobot_backend_tool("lerobot.record.status", req.model_dump(), publish=False)

    @app.post("/api/lerobot/train/start")
    async def post_lerobot_train_start(req: LeRobotAPIRequest) -> dict[str, object]:
        """Start LeRobot policy training."""
        return await services._call_lerobot_backend_tool("lerobot.train.start", req.model_dump(exclude_unset=True))

    @app.post("/api/lerobot/train/cancel")
    async def post_lerobot_train_cancel(req: LeRobotAPIRequest) -> dict[str, object]:
        """Cancel LeRobot policy training."""
        return await services._call_lerobot_backend_tool("lerobot.train.cancel", req.model_dump())

    @app.post("/api/lerobot/train/status")
    async def post_lerobot_train_status(req: LeRobotAPIRequest) -> dict[str, object]:
        """Return LeRobot training status."""
        return await services._call_lerobot_backend_tool("lerobot.train.status", req.model_dump(), publish=False)

    @app.post("/api/lerobot/wandb-local/start")
    async def post_lerobot_wandb_local_start(req: LeRobotAPIRequest) -> dict[str, object]:
        """Start a local W&B Server for LeRobot training dashboards."""
        return await services._call_lerobot_backend_tool("lerobot.wandb_local.start", req.model_dump())

    @app.post("/api/lerobot/wandb-local/stop")
    async def post_lerobot_wandb_local_stop(req: LeRobotAPIRequest) -> dict[str, object]:
        """Stop the local W&B Server tracked by the LeRobot bridge."""
        return await services._call_lerobot_backend_tool("lerobot.wandb_local.stop", req.model_dump())

    @app.post("/api/lerobot/wandb-local/status")
    async def post_lerobot_wandb_local_status(req: LeRobotAPIRequest) -> dict[str, object]:
        """Return local W&B Server status."""
        return await services._call_lerobot_backend_tool("lerobot.wandb_local.status", req.model_dump(), publish=False)

    @app.get("/api/lerobot/wandb-local/api-key")
    async def get_lerobot_wandb_local_api_key() -> dict[str, object]:
        """Return W&B local API key status without exposing the secret."""
        return services._public_wandb_local_api_key_settings(services._read_wandb_local_api_key_settings())

    @app.post("/api/lerobot/wandb-local/api-key")
    async def post_lerobot_wandb_local_api_key(req: LeRobotWandBLocalApiKeyRequest) -> dict[str, object]:
        """Save the W&B local API key to the local gitignored single-file store."""
        settings = services._write_wandb_local_api_key_settings(req.api_key, enabled=req.enabled, source="user")
        return services._public_wandb_local_api_key_settings(settings)

    def _saved_manipulation_rollout_fallback() -> dict[str, object]:
        """Use the selected saved manipulation task as the first standalone rollout profile."""
        profile = load_manipulation_agent_profile(paths=services.RUNTIME_PATHS)
        task_id = str(profile.get("task_id") or "transfer_to_utm")
        task_profiles = profile.get("task_profiles") if isinstance(profile.get("task_profiles"), dict) else {}
        task_profile = task_profiles.get(task_id) if isinstance(task_profiles, dict) else None
        return {**profile, **(task_profile if isinstance(task_profile, dict) else {})}

    def load_rollout():
        with ROBOT_LOCK:
            return load_lerobot_rollout_profile(
                fallback=_saved_manipulation_rollout_fallback(), paths=services.RUNTIME_PATHS,
            )

    def save_rollout(req):
        with ROBOT_LOCK:
            validate_inference_target(req, services.RUNTIME_PATHS)
            return save_lerobot_rollout_profile(_rollout_profile_from_request(req), paths=services.RUNTIME_PATHS)

    @app.get("/api/lerobot/rollout/config")
    async def get_lerobot_rollout_config() -> dict[str, object]:
        """Return saved standalone rollout defaults without selecting the newest checkpoint."""
        saved = (services.RUNTIME_PATHS.memory_root / "lerobot_rollout_profile.json").exists()
        return {
            "ok": True,
            "remote_inference_supported": True,
            "profile": load_rollout(),
            "profile_path": str(services.RUNTIME_PATHS.memory_root / "lerobot_rollout_profile.json"),
            "source": "saved_rollout_profile" if saved else "manipulation_agent_profile",
        }

    @app.post("/api/lerobot/rollout/config")
    async def post_lerobot_rollout_config(req: LeRobotAPIRequest) -> dict[str, object]:
        """Persist the standalone rollout selection and safety options."""
        profile = save_rollout(req)
        return {
            "ok": True,
            "tool": "lerobot.rollout.config.save",
            "profile": profile,
            "profile_path": str(services.RUNTIME_PATHS.memory_root / "lerobot_rollout_profile.json"),
            "source": "saved_rollout_profile",
            "message": "Standalone rollout defaults saved.",
        }

    @app.post("/api/lerobot/rollout/start")
    async def post_lerobot_rollout_start(req: LeRobotAPIRequest) -> dict[str, object]:
        """Start LeRobot policy rollout/inference."""
        return await services._call_lerobot_backend_tool("lerobot.rollout.start", req.model_dump())

    register_rollout(app, services, load_rollout, _rollout_profile_from_request, save_rollout)
    return (
        post_lerobot_teleoperate_start,
        post_lerobot_teleoperate_stop,
        get_lerobot_rollout_config,
    )
