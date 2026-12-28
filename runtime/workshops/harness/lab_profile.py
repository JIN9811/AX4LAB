"""A portable, per-laboratory workshop and its optional source checkout bindings."""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    format: Literal["ax4lab.workshop.v1"] = "ax4lab.workshop.v1"
    name: str = Field(default="Teaching lab", min_length=1)
    domain: Literal["gyroid", "airless_straight"] = "gyroid"
    printers: dict[Literal["left", "right"], str] = Field(
        default_factory=lambda: {"left": "Printer A", "right": "Printer B"}, min_length=1
    )
    scale: str = "Virtual balance"
    utm: str = "Virtual UTM"
    lhs: int = Field(default=4, ge=1)
    bo: int = Field(default=6, ge=0)
    seed: int = Field(default=11, ge=0, le=2**32 - 1)
    print_minutes: float = Field(default=120, gt=0)
    transfer_minutes: float = Field(default=2, ge=0)
    test_minutes: float = Field(default=30, gt=0)
    model: str = ""
    base_url: str = ""

    @model_validator(mode="after")
    def names(self):
        devices = [*self.printers.values(), self.scale, self.utm]
        if any(not d.strip() for d in devices) or len(set(devices)) != len(devices):
            raise ValueError("Give each simulated device a distinct name.")
        if self.base_url:
            url = urlsplit(self.base_url)
            if (
                url.scheme not in ("http", "https")
                or not url.hostname
                or url.username
                or url.password
                or url.query
                or url.fragment
                or not self.model
            ):
                raise ValueError(
                    "Supply a model and an HTTP base URL without credentials or query parameters."
                )
        return self


def read_profile(room=None):
    default = room or os.environ.get("AX4LAB_WORKSHOP_ROOM")
    if default and (source := Path(default) / "lab.json").is_file():
        return Profile.model_validate_json(source.read_bytes())
    return Profile()


def initialize(room, profile):
    """Fill missing files without overwriting existing equipment or student data."""
    room.mkdir(mode=0o700, parents=True, exist_ok=True)
    files = {
        "lab.json": profile.model_dump(),
        "installation.json": {
            "schema": "atr.installation.v1",
            "resources": {key: {} for key in ("utm", "realsense", "lerobot", "slicer", "isaac")},
        },
        "bindings.json": {
            "schema": "atr.path_bindings.v1",
            "stores": {
                key + "_root": "private/" + key
                for key in (
                    "run",
                    "memory",
                    "artifact",
                    "output",
                    "source_inbox",
                    "user_file",
                    "log",
                )
            },
        },
    }
    for name, data in files.items():
        path = room / name
        if not path.exists():
            with path.open("x", encoding="utf-8") as target:
                json.dump(data, target, ensure_ascii=False, indent=2)
                target.write("\n")


def bind_room(room):
    """Use existing AX4LAB bindings for the private data and installation resources."""
    from utils.installation_profile import load_installation_profile
    from utils.runtime_paths import current_paths

    os.environ.update(
        AX4LAB_WORKSHOP_ROOM=str(room),
        ATR_PATH_BINDINGS=str(room / "bindings.json"),
        ATR_INSTALL_PROFILE=str(room / "installation.json"),
    )
    return load_installation_profile(current_paths())


def compute_inventory():
    """Report visible CPU and GPU resources without loading a model or CUDA runtime."""
    cpus = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count()
    info = {"cpu_threads": cpus, "architecture": platform.machine(), "gpus": []}
    if tool := shutil.which("nvidia-smi"):
        try:
            r = subprocess.run(
                [tool, "--query-gpu=name,memory.total", "--format=csv,noheader"],
                timeout=4,
                capture_output=True,
                check=True,
                text=True,
            )
            info["gpus"] = r.stdout.strip().splitlines()
        except (OSError, subprocess.SubprocessError):
            info["gpu_probe"] = "nvidia-smi unavailable or timed out"
    elif platform.system() == "Darwin" and platform.machine() == "arm64":
        info["gpu_probe"] = "Apple silicon, Metal availability untested"
    elif Path("/sys/class/drm").is_dir():
        for dev in sorted(Path("/sys/class/drm").glob("card[0-9]*/device/vendor")):
            info["gpus"].append(
                {"0x1002": "AMD", "0x8086": "Intel", "0x10de": "NVIDIA"}.get(
                    dev.read_text().strip(), "DRM"
                )
                + " "
                + dev.parts[-3]
            )
    return info
