"""Run Rebot software regressions using mock motors and saved left/right trajectories."""
import argparse
import io
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile

from deployment_audit import REPO, git, revision

MOCK_TESTS = (
    "tests/test_control.py",
    "tests/test_hardware_hold.py",
    "tests/test_local_trajectory.py",
)


def run_suite(root):
    root = root.resolve()
    print(f"Mock and recorded trajectory tests: {root}", flush=True)
    env = {**os.environ, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1", "PYTEST_ADDOPTS": "",
           "PYTEST_PLUGINS": "", "REBOT_REGRESSION_VR_ROOT": str(root)}
    command = [sys.executable, "-I", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider",
               "-c", str(root / "pytest.ini"), "-o", "pythonpath=src/rebot_vr_mock",
               *MOCK_TESTS, str(REPO / "diagnostics/recorded_trajectory_check.py")]
    return subprocess.run(command, cwd=root, env=env).returncode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--revision", help="test this committed release (default: HEAD)")
    group.add_argument("--vr-root", type=Path, help="test this VR working tree, including local edits")
    args = parser.parse_args()
    try:
        if args.vr_root:
            return run_suite(args.vr_root)
        commit = revision(REPO, args.revision or "HEAD")
        print(f"Testing packaged VR at {commit}", flush=True)
        contents = git(REPO, "archive", commit + ":vr-moveit", "--",
                       "pytest.ini", "src/rebot_vr_mock/rebot_vr_mock", *MOCK_TESTS)
        with tempfile.TemporaryDirectory(prefix="rebot-offline-") as tmp:
            with tarfile.open(fileobj=io.BytesIO(contents)) as archive:
                archive.extractall(tmp, filter="data")
            return run_suite(Path(tmp))
    except (OSError, ValueError, subprocess.CalledProcessError, tarfile.TarError) as error:
        detail = os.fsdecode(error.stderr).strip() if isinstance(error, subprocess.CalledProcessError) else ""
        print(f"regression setup failed: {error} {detail}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
