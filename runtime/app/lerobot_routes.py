"""LeRobot workspace: dataset, simulation, ports and mirror operations."""
from __future__ import annotations

import asyncio
from typing import Callable, Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse

from app.lerobot_requests import LeRobotAPIRequest, LeRobotBrowseRequest, LeRobotDevicePortAPIRequest
from mcp_tools.lerobot_schemas import IsaacLabSyntheticRequest


def install_lerobot_routes(app: FastAPI, *, bridge: Callable, publish: Callable, call_tool: Callable) -> None:
    """Bind to the host app. Resolve the selected bridge for each request."""
    @app.get("/api/lerobot/policies")
    async def get_lerobot_policies() -> dict[str, object]:
        """Return configured and locally discovered LeRobot policy choices."""
        return bridge().policies_list({"mode": "test"})


    @app.post("/api/lerobot/files/browse")
    async def post_lerobot_files_browse(req: LeRobotBrowseRequest) -> dict[str, object]:
        """Browse allowed local LeRobot dataset/policy/output roots for GUI path selection."""
        return bridge().browse_paths(req.model_dump())


    @app.post("/api/lerobot/files/pick")
    async def post_lerobot_files_pick(req: LeRobotBrowseRequest) -> dict[str, object]:
        """Open a native local file/folder picker for the LeRobot GUI."""
        return bridge().pick_path(req.model_dump())


    @app.post("/api/lerobot/visualize/dataset")
    async def post_lerobot_visualize_dataset(req: LeRobotAPIRequest) -> dict[str, object]:
        """Return local LeRobot dataset metadata and media candidates for lightweight preview."""
        result = bridge().visualize_dataset(req.model_dump())
        return await publish(result)


    @app.post("/api/lerobot/augment/isaac")
    async def post_lerobot_augment_isaac(req: LeRobotAPIRequest) -> dict[str, object]:
        """Build Isaac Sim augmentation sidecars for the selected LeRobot dataset."""
        result = bridge().augment_isaac_dataset(req.model_dump())
        return await publish(result)


    @app.post("/api/lerobot/augment/status")
    async def post_lerobot_augment_status(req: LeRobotAPIRequest) -> dict[str, object]:
        """Return Isaac Sim augmentation job progress."""
        result = bridge().augment_isaac_status(req.model_dump())
        return await publish(result)


    @app.post("/api/lerobot/augment/preview")
    async def post_lerobot_augment_preview(req: LeRobotAPIRequest) -> dict[str, object]:
        """Return deterministic side-by-side preview rows for Isaac augmentation variants."""
        result = bridge().augment_isaac_preview(req.model_dump())
        return await publish(result)


    @app.post("/api/lerobot/isaac-lab/validate")
    async def post_lerobot_isaac_lab_validate(req: IsaacLabSyntheticRequest) -> dict[str, object]:
        """Run non-actuating Isaac Lab synthetic validation checks."""
        result = bridge().isaac_lab_validate(req.model_dump(mode="json"))
        return await publish(result)


    @app.post("/api/lerobot/isaac-lab/prepare")
    async def post_lerobot_isaac_lab_prepare(req: IsaacLabSyntheticRequest) -> dict[str, object]:
        """Run Isaac Lab synthetic digital-twin preflight and write artifacts."""
        result = bridge().isaac_lab_prepare(req.model_dump(mode="json"))
        return await publish(result)


    @app.post("/api/lerobot/isaac-lab/build-synthetic")
    async def post_lerobot_isaac_lab_build_synthetic(req: IsaacLabSyntheticRequest) -> dict[str, object]:
        """Build the validation-first Isaac Lab synthetic manifests."""
        result = bridge().isaac_lab_build_synthetic(req.model_dump(mode="json"))
        return await publish(result)


    @app.post("/api/lerobot/isaac-lab/run-replicator-worker")
    async def post_lerobot_isaac_lab_run_replicator_worker(req: IsaacLabSyntheticRequest) -> dict[str, object]:
        """Run the Isaac Sim Replicator worker and refresh synthetic manifests."""
        result = bridge().isaac_lab_run_replicator_worker(req.model_dump(mode="json"))
        return await publish(result)


    @app.post("/api/lerobot/isaac-lab/preview")
    async def post_lerobot_isaac_lab_preview(req: IsaacLabSyntheticRequest) -> dict[str, object]:
        """Return preview card metadata for the latest Isaac Lab synthetic run."""
        result = bridge().isaac_lab_preview(req.model_dump(mode="json"))
        return await publish(result)


    @app.post("/api/lerobot/isaac-lab/export-hdf5")
    async def post_lerobot_isaac_lab_export_hdf5(req: IsaacLabSyntheticRequest) -> dict[str, object]:
        """Write HDF5 export hook summaries for the latest Isaac Lab synthetic run."""
        result = bridge().isaac_lab_export_hdf5(req.model_dump(mode="json"))
        return await publish(result)


    @app.post("/api/lerobot/isaac-lab/annotate")
    async def post_lerobot_isaac_lab_annotate(req: IsaacLabSyntheticRequest) -> dict[str, object]:
        """Write the Isaac Lab Mimic annotation command summary."""
        result = bridge().isaac_lab_annotate(req.model_dump(mode="json"))
        return await publish(result)


    @app.post("/api/lerobot/isaac-lab/generate-mimic")
    async def post_lerobot_isaac_lab_generate_mimic(req: IsaacLabSyntheticRequest) -> dict[str, object]:
        """Run the named Isaac Lab Mimic generation step."""
        result = bridge().isaac_lab_generate_mimic(req.model_dump(mode="json"))
        return await publish(result)


    @app.post("/api/lerobot/isaac-lab/mimic-rgbd/render-missing")
    async def post_lerobot_isaac_lab_mimic_rgbd_render_missing(req: IsaacLabSyntheticRequest) -> dict[str, object]:
        """Render the Isaac Lab Mimic RGB-D sidecar without using the recording RGB-D renderer."""
        result = bridge().isaac_lab_render_mimic_rgbd(req.model_dump(mode="json"))
        return await publish(result)


    @app.post("/api/lerobot/isaac-lab/train-il")
    async def post_lerobot_isaac_lab_train_il(req: IsaacLabSyntheticRequest) -> dict[str, object]:
        """Write the Isaac Lab robomimic IL training command summary."""
        result = bridge().isaac_lab_train_il(req.model_dump(mode="json"))
        return await publish(result)


    @app.post("/api/lerobot/isaac-lab/eval-il")
    async def post_lerobot_isaac_lab_eval_il(req: IsaacLabSyntheticRequest) -> dict[str, object]:
        """Write the Isaac Lab robomimic IL evaluation command summary."""
        result = bridge().isaac_lab_eval_il(req.model_dump(mode="json"))
        return await publish(result)


    @app.post("/api/lerobot/isaac-lab/run-e2e")
    async def post_lerobot_isaac_lab_run_e2e(req: IsaacLabSyntheticRequest) -> dict[str, object]:
        """Run the non-actuating Isaac Lab Mimic + IL sidecar sequence."""
        result = bridge().isaac_lab_run_e2e(req.model_dump(mode="json"))
        return await publish(result)


    @app.post("/api/lerobot/isaac-lab/domain-mimic/run")
    async def post_lerobot_isaac_lab_domain_mimic_run(req: IsaacLabSyntheticRequest) -> dict[str, object]:
        """Run the live Domain Randomization + Mimic launcher sequence."""
        result = bridge().isaac_lab_run_e2e(req.model_dump(mode="json"))
        return await publish(result)


    @app.post("/api/lerobot/isaac-lab/run-live-e2e-check")
    async def post_lerobot_isaac_lab_run_live_e2e_check(req: IsaacLabSyntheticRequest) -> dict[str, object]:
        """Launch the live Isaac Lab Mimic + IL 10s x 3 validation runner."""
        result = bridge().isaac_lab_run_live_e2e_check(req.model_dump(mode="json"))
        return await publish(result)


    @app.post("/api/lerobot/isaac-lab/live-e2e/status")
    async def post_lerobot_isaac_lab_live_e2e_status(req: IsaacLabSyntheticRequest) -> dict[str, object]:
        """Return the latest or requested live Isaac Lab E2E validation job."""
        return bridge().isaac_lab_live_e2e_status(req.model_dump(mode="json"))


    @app.post("/api/lerobot/isaac-lab/live-e2e/stop")
    async def post_lerobot_isaac_lab_live_e2e_stop(req: IsaacLabSyntheticRequest) -> dict[str, object]:
        """Stop the latest or requested live Isaac Lab E2E validation job."""
        return bridge().isaac_lab_live_e2e_stop(req.model_dump(mode="json"))


    @app.post("/api/lerobot/isaac-lab/run-mimic-smoke")
    async def post_lerobot_isaac_lab_run_mimic_smoke(req: IsaacLabSyntheticRequest) -> dict[str, object]:
        """Validate and write the Isaac Lab Mimic smoke launch artifact."""
        result = bridge().isaac_lab_run_mimic_smoke(req.model_dump(mode="json"))
        return await publish(result)


    @app.post("/api/lerobot/isaac-lab/run-mimic")
    async def post_lerobot_isaac_lab_run_mimic(req: IsaacLabSyntheticRequest) -> dict[str, object]:
        """Run the Isaac Lab Mimic branch or its deterministic dry-run runner."""
        result = bridge().isaac_lab_run_mimic(req.model_dump(mode="json"))
        return await publish(result)


    @app.post("/api/lerobot/isaac-lab/mimic/status")
    async def post_lerobot_isaac_lab_mimic_status(req: IsaacLabSyntheticRequest) -> dict[str, object]:
        """Return the latest or requested Isaac Lab Mimic job state."""
        return bridge().isaac_lab_mimic_status(req.model_dump(mode="json"))


    @app.post("/api/lerobot/isaac-lab/mimic/stop")
    async def post_lerobot_isaac_lab_mimic_stop(req: IsaacLabSyntheticRequest) -> dict[str, object]:
        """Stop the latest or requested Isaac Lab Mimic job."""
        return bridge().isaac_lab_mimic_stop(req.model_dump(mode="json"))


    @app.post("/api/lerobot/isaac-lab/run-rl-teacher-smoke")
    async def post_lerobot_isaac_lab_run_rl_teacher_smoke(req: IsaacLabSyntheticRequest) -> dict[str, object]:
        """Validate and write the Isaac Lab RL teacher smoke launch artifact."""
        result = bridge().isaac_lab_run_rl_teacher_smoke(req.model_dump(mode="json"))
        return await publish(result)


    @app.post("/api/lerobot/isaac-lab/run-rl-teacher")
    async def post_lerobot_isaac_lab_run_rl_teacher(req: IsaacLabSyntheticRequest) -> dict[str, object]:
        """Run the Isaac Lab RL teacher branch or its deterministic dry-run runner."""
        result = bridge().isaac_lab_run_rl_teacher(req.model_dump(mode="json"))
        return await publish(result)


    @app.post("/api/lerobot/isaac-lab/rl-teacher/status")
    async def post_lerobot_isaac_lab_rl_teacher_status(req: IsaacLabSyntheticRequest) -> dict[str, object]:
        """Return the latest or requested Isaac Lab RL teacher job state."""
        return bridge().isaac_lab_rl_teacher_status(req.model_dump(mode="json"))


    @app.post("/api/lerobot/isaac-lab/rl-teacher/stop")
    async def post_lerobot_isaac_lab_rl_teacher_stop(req: IsaacLabSyntheticRequest) -> dict[str, object]:
        """Stop the latest or requested Isaac Lab RL teacher job."""
        return bridge().isaac_lab_rl_teacher_stop(req.model_dump(mode="json"))


    @app.post("/api/lerobot/isaac-lab/e2e-smoke")
    async def post_lerobot_isaac_lab_e2e_smoke(req: IsaacLabSyntheticRequest) -> dict[str, object]:
        """Run a non-actuating 5x10 synthetic workflow smoke through GUI-equivalent bridge methods."""
        result = bridge().isaac_lab_run_e2e_smoke(req.model_dump(mode="json"))
        return await publish(result)


    @app.post("/api/lerobot/isaac-lab/status")
    async def post_lerobot_isaac_lab_status(req: IsaacLabSyntheticRequest) -> dict[str, object]:
        """Return latest Isaac Lab synthetic status without launching runtimes."""
        return bridge().isaac_lab_status(req.model_dump(mode="json"))


    @app.post("/api/lerobot/isaac-lab/check-outputs")
    async def post_lerobot_isaac_lab_check_outputs(req: IsaacLabSyntheticRequest) -> dict[str, object]:
        """Check latest Isaac Lab synthetic artifacts without launching runtimes."""
        return bridge().isaac_lab_check_outputs(req.model_dump(mode="json"))


    @app.post("/api/lerobot/isaac-rgbd/render/start")
    async def post_lerobot_isaac_rgbd_render_start(req: LeRobotAPIRequest) -> dict[str, object]:
        """Start or resume post-record Isaac RGB-D rendering for missing frames."""
        result = bridge().isaac_rgbd_render_start(req.model_dump())
        return await publish(result)


    @app.post("/api/lerobot/isaac-rgbd/render/status")
    async def post_lerobot_isaac_rgbd_render_status(req: LeRobotAPIRequest) -> dict[str, object]:
        """Return post-record Isaac RGB-D render progress."""
        return bridge().isaac_rgbd_render_status(req.model_dump())


    @app.post("/api/lerobot/isaac-rgbd/render/stop")
    async def post_lerobot_isaac_rgbd_render_stop(req: LeRobotAPIRequest) -> dict[str, object]:
        """Request a safe stop for post-record Isaac RGB-D rendering."""
        return bridge().isaac_rgbd_render_stop(req.model_dump())


    @app.post("/api/lerobot/visualize/start")
    async def post_lerobot_visualize_start(req: LeRobotAPIRequest) -> dict[str, object]:
        """Start LeRobot's dataset visualizer."""
        return await call_tool("lerobot.visualize.start", req.model_dump())


    @app.post("/api/lerobot/visualize/stop")
    async def post_lerobot_visualize_stop(req: LeRobotAPIRequest) -> dict[str, object]:
        """Stop a LeRobot dataset visualizer session."""
        return await call_tool("lerobot.visualize.stop", req.model_dump())


    @app.post("/api/lerobot/visualize/status")
    async def post_lerobot_visualize_status(req: LeRobotAPIRequest) -> dict[str, object]:
        """Return LeRobot dataset visualizer status."""
        return await call_tool("lerobot.visualize.status", req.model_dump(), publish=False)


    @app.get("/api/lerobot/visualization/file")
    async def get_lerobot_visualization_file(path: str) -> FileResponse:
        """Serve an allowed local LeRobot dataset media file."""
        try:
            file_path = bridge().visualization_file_path(path)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        return FileResponse(file_path, headers={"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox"})


    @app.get("/api/lerobot/ports")
    async def get_lerobot_ports(
        profile_id: str = "",
        mode: Literal["live", "test", "replay", "fault-injection"] = "test",
    ) -> dict[str, object]:
        """Discover robot/teleop ports or return deterministic test ports."""
        result = bridge().find_ports({"profile_id": profile_id, "mode": mode})
        return await publish(result)


    @app.post("/api/lerobot/ports/baseline")
    async def post_lerobot_ports_baseline(req: LeRobotDevicePortAPIRequest) -> dict[str, object]:
        """Save current serial/camera state before reconnecting a target LeRobot device."""
        result = bridge().ports_baseline(req.model_dump())
        return await publish(result)


    @app.post("/api/lerobot/ports/detect")
    async def post_lerobot_ports_detect(req: LeRobotDevicePortAPIRequest) -> dict[str, object]:
        """Detect and save the target LeRobot device that appeared after the baseline."""
        result = await asyncio.to_thread(bridge().ports_detect, req.model_dump())
        return await publish(result)


    @app.post("/api/lerobot/ports/save")
    async def post_lerobot_ports_save(req: LeRobotDevicePortAPIRequest) -> dict[str, object]:
        """Persist an explicitly selected LeRobot follower/leader/camera port."""
        result = bridge().ports_save(req.model_dump())
        return await publish(result)


    @app.post("/api/lerobot/ports/delete")
    async def post_lerobot_ports_delete(req: LeRobotDevicePortAPIRequest) -> dict[str, object]:
        """Remove a saved LeRobot follower/leader/camera port entry."""
        result = bridge().ports_delete(req.model_dump())
        return await publish(result)


    @app.post("/api/lerobot/camera/test")
    async def post_lerobot_camera_test(req: LeRobotDevicePortAPIRequest) -> dict[str, object]:
        """Capture one LeRobot camera test frame or a deterministic test-mode preview."""
        result = bridge().camera_test(req.model_dump(exclude_unset=True))
        return await publish(result)


    @app.post("/api/lerobot/profiles/validate")
    async def post_lerobot_profile_validate(req: LeRobotAPIRequest) -> dict[str, object]:
        """Validate a LeRobot robot profile."""
        result = await asyncio.to_thread(bridge().profiles_validate, req.model_dump())
        return await publish(result)


    @app.post("/api/lerobot/mirror/joint-mapping")
    async def post_lerobot_mirror_joint_mapping(req: LeRobotAPIRequest) -> dict[str, object]:
        """Return the physical follower to Isaac Sim joint mapping."""
        result = bridge().mirror_joint_mapping(req.model_dump())
        return await publish(result)


    @app.post("/api/lerobot/mirror/state-probe")
    async def post_lerobot_mirror_state_probe(req: LeRobotAPIRequest) -> dict[str, object]:
        """Read current follower joint state for Isaac mirror mode without commanding motion."""
        result = bridge().mirror_joint_state_probe(req.model_dump())
        return await publish(result)


    @app.post("/api/lerobot/mirror/receiver-health")
    async def post_lerobot_mirror_receiver_health(req: LeRobotAPIRequest) -> dict[str, object]:
        """Check the Isaac mirror receiver before synchronized live execution."""
        result = bridge().mirror_receiver_health(req.model_dump())
        return await publish(result)


    @app.post("/api/lerobot/mirror/receiver-verify")
    async def post_lerobot_mirror_receiver_verify(req: LeRobotAPIRequest) -> dict[str, object]:
        """Post one mirror sample and confirm the Isaac receiver reports it as latest state."""
        result = bridge().mirror_receiver_verify(req.model_dump())
        return await publish(result)


    @app.post("/api/lerobot/mirror/receiver-process/start")
    async def post_lerobot_mirror_receiver_process_start(req: LeRobotAPIRequest) -> dict[str, object]:
        """Start the managed Isaac mirror receiver process."""
        result = bridge().mirror_receiver_process_start(req.model_dump())
        return await publish(result)


    @app.post("/api/lerobot/mirror/receiver-process/status")
    async def post_lerobot_mirror_receiver_process_status(req: LeRobotAPIRequest) -> dict[str, object]:
        """Return the managed Isaac mirror receiver process status."""
        result = bridge().mirror_receiver_process_status(req.model_dump())
        return await publish(result)


    @app.post("/api/lerobot/mirror/receiver-process/stop")
    async def post_lerobot_mirror_receiver_process_stop(req: LeRobotAPIRequest) -> dict[str, object]:
        """Stop the managed Isaac mirror receiver process."""
        result = bridge().mirror_receiver_process_stop(req.model_dump())
        return await publish(result)


    @app.post("/api/lerobot/mirror/loop/start")
    async def post_lerobot_mirror_loop_start(req: LeRobotAPIRequest) -> dict[str, object]:
        """Start an Isaac Sim follower-state mirror loop."""
        result = bridge().mirror_loop_start(req.model_dump())
        return await publish(result)


    @app.post("/api/lerobot/mirror/loop/stop")
    async def post_lerobot_mirror_loop_stop(req: LeRobotAPIRequest) -> dict[str, object]:
        """Stop an Isaac Sim follower-state mirror loop."""
        result = bridge().mirror_loop_stop(req.model_dump())
        return await publish(result)


    @app.post("/api/lerobot/mirror/loop/status")
    async def post_lerobot_mirror_loop_status(req: LeRobotAPIRequest) -> dict[str, object]:
        """Return Isaac Sim follower-state mirror loop status."""
        result = bridge().mirror_loop_status(req.model_dump())
        return await publish(result)
