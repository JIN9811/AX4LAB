"""Installed model identities shown before the operator loads an inference worker."""
import json
from pathlib import Path
import subprocess

from grasp_model_assets import digest_file


def _revision(checkout):
    if not (checkout / ".git").exists():
        return None
    result = subprocess.run(["git", "-C", str(checkout), "rev-parse", "--short=8", "HEAD"],
                            capture_output=True, text=True, timeout=5)
    return result.stdout.strip() if result.returncode == 0 else None


def _graspnet(args):
    parts = []
    revision = _revision(args.runtime / "graspnet-baseline")
    if revision:
        parts.append(f"baseline {revision}")
    checkpoint = args.runtime / "checkpoint-rs.tar"
    if checkpoint.is_file():
        parts.append(f"RealSense SHA256 {digest_file(checkpoint)[:8]}")
    return " · ".join(parts) or None


def _yolo(args):
    config = json.loads(args.yolo_config.read_text())
    name = Path(config["yolo"]["model_name"]).name
    if not name:
        return None
    # Query the inference interpreter, which can inherit packages outside its venv.
    python = args.yolo_runtime / "venv/bin/python"
    cmd = [str(python), "-c", "from importlib.metadata import version; print(version('ultralytics'))"]
    if python.is_file():
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
        if result.returncode == 0 and result.stdout.strip():
            return f"{name} · Ultralytics {result.stdout.strip()}"
    return name


def _foundationpose(args):
    revision = _revision(args.foundation_runtime / "FoundationPose")
    if not revision:
        return None
    config = json.loads(args.foundation_config.read_text())
    weights = sorted(Path(key).parent.name for key in config["weights_sha256"] if key.endswith(".pth"))
    return " · ".join([f"rev {revision}", *weights])


def model_versions(args):
    result = {}
    for name, read in (("graspnet", _graspnet), ("yolo", _yolo), ("foundationpose", _foundationpose)):
        try:
            result[name] = read(args)
        except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
            result[name] = None
    return result
