"""Robot datasets: AX4LAB web interface."""

from __future__ import annotations

from fastapi import FastAPI
from app.lerobot_requests import LeRobotAPIRequest, LeRobotDatasetManageRequest


def install_robot_datasets(app: FastAPI, services):
    @app.post("/api/lerobot/rollout/stop")
    async def post_lerobot_rollout_stop(req: LeRobotAPIRequest) -> dict[str, object]:
        """Stop LeRobot policy rollout/inference."""
        return await services._call_lerobot_backend_tool("lerobot.rollout.stop", req.model_dump())

    @app.post("/api/lerobot/rollout/status")
    async def post_lerobot_rollout_status(req: LeRobotAPIRequest) -> dict[str, object]:
        """Return LeRobot rollout status."""
        return await services._call_lerobot_backend_tool("lerobot.rollout.status", req.model_dump(), publish=False)

    @app.post("/api/lerobot/dataset/inspect")
    async def post_lerobot_dataset_inspect(req: LeRobotAPIRequest) -> dict[str, object]:
        """Inspect a LeRobot dataset path/repo."""
        result = services._lerobot_bridge().dataset_inspect(req.model_dump())
        return await services._publish_lerobot_result(result)

    @app.post("/api/lerobot/dataset-manage/list")
    async def post_lerobot_dataset_manage_list(req: LeRobotDatasetManageRequest) -> dict[str, object]:
        """List locally available LeRobot datasets for merge/split/delete workflows."""
        result = services._lerobot_bridge().dataset_manage_list(req.model_dump(mode="json", exclude_none=True))
        return await services._publish_lerobot_result(result)

    @app.post("/api/lerobot/dataset-manage/merge")
    async def post_lerobot_dataset_manage_merge(req: LeRobotDatasetManageRequest) -> dict[str, object]:
        """Merge selected local LeRobot datasets into a new reindexed dataset."""
        result = services._lerobot_bridge().dataset_manage_merge(req.model_dump(mode="json", exclude_none=True))
        return await services._publish_lerobot_result(result)

    @app.post("/api/lerobot/dataset-manage/split")
    async def post_lerobot_dataset_manage_split(req: LeRobotDatasetManageRequest) -> dict[str, object]:
        """Split one local LeRobot dataset into one or more reindexed datasets."""
        result = services._lerobot_bridge().dataset_manage_split(req.model_dump(mode="json", exclude_none=True))
        return await services._publish_lerobot_result(result)

    @app.post("/api/lerobot/dataset-manage/delete")
    async def post_lerobot_dataset_manage_delete(req: LeRobotDatasetManageRequest) -> dict[str, object]:
        """Create a compacted local dataset after deleting selected episodes."""
        result = services._lerobot_bridge().dataset_manage_delete(req.model_dump(mode="json", exclude_none=True))
        return await services._publish_lerobot_result(result)

    @app.post("/api/lerobot/policy/download")
    async def post_lerobot_policy_download(req: LeRobotAPIRequest) -> dict[str, object]:
        """Dry-run or gated LeRobot policy download."""
        result = services._lerobot_bridge().policy_download(req.model_dump())
        return await services._publish_lerobot_result(result)
