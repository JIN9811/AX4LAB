"""Verify offline laboratory admission from a tracked snapshot with no device access."""
import argparse
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dependencies", required=True, type=Path,
                        help="Existing isolated runtime/test environment; no installation")
    parser.add_argument("--revision", default="HEAD", help="Tracked Git revision to verify")
    args = parser.parse_args()
    runtime = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(runtime))
    from tools.repository_layout.sandbox import export_tracked, sandbox_command

    with TemporaryDirectory(prefix="ax4lab-offline-") as folder:
        snapshot = Path(folder) / "snapshot"
        export_tracked(runtime.parent, snapshot, revision=args.revision)
        command = sandbox_command(snapshot, args.dependencies, [
            "python", "-m", "pytest", "-q", "-p", "pytest_asyncio.plugin", "-p", "no:cacheprovider",
            "tests/integration/test_virtual_endpoint_rehearsal.py",
            "tests/unit/test_offline_source_selection.py",
            "tests/unit/test_disconnected_kit_boundary.py",
            "tests/unit/test_multi_fidelity_strategy.py",
            "tests/unit/test_offline_schedule_replay.py",
        ], cwd="/snapshot/runtime")
        command[command.index("--remount-ro"):command.index("--remount-ro")] = [
            "--setenv", "AX4LAB_DISCONNECTED_LAB", "1",
        ]
        return subprocess.run(command, timeout=120, check=False).returncode


if __name__ == "__main__":
    sys.exit(main())
