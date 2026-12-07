"""The check-only command must leave a selected checkout byte-for-byte intact."""
from pathlib import Path
import shutil
import subprocess

import pytest


def test_patch_preflight_requires_an_explicit_nonempty_checkout(tmp_path, monkeypatch):
    script = Path(__file__).resolve().parents[2] / "install/apply_lerobot_d405_patch.sh"
    monkeypatch.setenv("LEROBOT_ROOT", str(tmp_path / "unselected"))
    result = subprocess.run(["bash", str(script), "--check", ""], capture_output=True, text=True)
    assert result.returncode == 2
    assert "usage:" in result.stderr
    assert "unselected" not in result.stderr


@pytest.mark.parametrize("before,status,code", [
    ("base\n", "applicable", 0), ("patched\n", "already applied", 0),
    ("different\n", "incompatible", 1),
])
def test_patch_preflight_classifies_bytes_without_applying(tmp_path, before, status, code):
    runtime = Path(__file__).resolve().parents[2]
    script = tmp_path / "runtime/install/apply_lerobot_d405_patch.sh"
    script.parent.mkdir(parents=True)
    shutil.copyfile(runtime / "install/apply_lerobot_d405_patch.sh", script)
    patch = tmp_path / "runtime/patches/lerobot/spark_realsense_d405_rsusb.patch"
    patch.parent.mkdir(parents=True)
    patch.write_text("diff --git a/driver b/driver\n--- a/driver\n+++ b/driver\n@@ -1 +1 @@\n-base\n+patched\n")
    checkout = tmp_path / "fixture source"
    subprocess.run(["git", "init", "-q", str(checkout)], check=True)
    driver = checkout / "driver"
    driver.write_text(before)
    result = subprocess.run(["bash", str(script), "--check", str(checkout)], capture_output=True, text=True)
    assert result.returncode == code, result.stdout + result.stderr
    assert status in result.stdout.lower()
    assert driver.read_text() == before
    assert not (checkout / ".git/index").exists()
