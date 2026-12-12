"""Local v3 edits using the pinned LeRobot dataset and video implementations."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory


def materialize(request):
    from lerobot.datasets.dataset_tools import merge_datasets, split_dataset
    from lerobot.datasets.lerobot_dataset import LeRobotDataset

    destination = Path(request["destination"])
    with TemporaryDirectory(dir=destination.parent) as temp:
        parts = []
        for i, item in enumerate(request["sources"]):
            dataset = LeRobotDataset(item["repo_id"], root=Path(item["path"]))
            indices = item["episodes"]
            if len(request["sources"]) == 1:
                split_dataset(dataset, {destination.name: indices}, output_dir=destination.parent)
                return
            if indices != list(range(dataset.meta.total_episodes)):
                key = f"part{i}"
                dataset = split_dataset(dataset, {key: indices}, output_dir=temp)[key]
            parts.append(dataset)
        merge_datasets(parts, request["repo_id"], output_dir=destination, concatenate_videos=False)


if __name__ == "__main__":
    materialize(json.load(sys.stdin))
