"""Exercise the operator's read-only diagnostic entry point without an external environment."""
import builtins
from dataclasses import replace
import json
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import doctor
from test_portable_doctor import checkout, forbidden


def test_distributions_include_the_doctor_dependency():
    runtime = Path(__file__).resolve().parents[2]
    manifest = json.loads((runtime / "distribution-files.json").read_text())
    helper = "utils/lerobot_preflight.py"
    assert helper in manifest["wheel"]
    assert {helper, "scripts/doctor.py", "scripts/lerobot_managed_replay.py"} <= set(manifest["sdist"])


@pytest.fixture
def installation(checkout, tmp_path):
    source = tmp_path / "requested source"
    source.mkdir()
    (source / "pyproject.toml").write_text('[project]\nname="lerobot"\nversion="0.3.4"\n')
    (source / "src/lerobot").mkdir(parents=True)
    (source / "src/lerobot/__init__.py").touch()
    prefix = tmp_path / "pinned-env"
    binary = prefix / "bin/python"
    binary.parent.mkdir(parents=True)
    binary.write_text("#!/bin/sh\nexit 99\n")
    binary.chmod(0o755)
    site = prefix / "lib/python3.12/site-packages"
    dist = site / "lerobot-0.3.4.dist-info"
    dist.mkdir(parents=True)
    (dist / "METADATA").write_text("Name: lerobot\nVersion: 0.3.4\n")
    (dist / "direct_url.json").write_text(json.dumps({"url":source.as_uri(),"dir_info":{"editable":True}}))
    plugin = site / "fixture_plugin-1.0.dist-info"
    plugin.mkdir()
    (plugin / "METADATA").write_text("Name: fixture-plugin\nVersion: 1.0\n")
    dataset = tmp_path / "episode"
    (dataset / "meta").mkdir(parents=True)
    (dataset / "meta/info.json").write_text('{"codebase_version":"v2.1"}')
    return source, binary, dist, dataset


@pytest.mark.parametrize("case,ok", [
    ("match", True), ("version", False), ("origin", False), ("missing_metadata", False),
    ("missing_python", False), ("duplicate", False), ("wrong_plugin", False),
    ("v3", False), ("secret_origin", False), ("absent_version", False),
    ("invalid_pin", False), ("local_variant", False), ("bad_origin", False),
])
def test_selected_environment_evidence(checkout, installation, monkeypatch, capsys, case, ok):
    source, binary, dist, dataset = installation
    if case == "version":
        (source / "pyproject.toml").write_text('[project]\nname="lerobot"\nversion="0.5.1"\n')
    if case in {"origin", "secret_origin"}:
        url = source.with_name("other").as_uri() if case == "origin" else "https://user:private-pass@example.invalid/secret-path"
        (dist / "direct_url.json").write_text(json.dumps({"url":url, "dir_info":{"editable":True}}))
    if case == "missing_metadata":
        (dist / "METADATA").unlink()
    if case == "missing_python":
        binary.unlink()
    if case == "duplicate":
        duplicate = dist.with_name("lerobot-0.5.1.dist-info")
        duplicate.mkdir()
        (duplicate / "METADATA").write_text("Name: lerobot\nVersion: 0.5.1\n")
    if case == "local_variant":
        (dist.parent / "fixture_plugin-1.0.dist-info/METADATA").write_text("Name: fixture-plugin\nVersion: 1.0+other\n")
    if case == "bad_origin":
        (dist / "direct_url.json").write_text('{"dir_info":{"editable": true}}')
    if case == "v3":
        (dataset / "meta/info.json").write_text('{"codebase_version":"v3.0"}')
    if case == "absent_version":
        (source / "pyproject.toml").write_text('[project]\nname="lerobot"\ndynamic=["version"]\n')
    required = "fixture-plugin==9" if case == "wrong_plugin" else "fixture-plugin==1.0"
    if case == "invalid_pin":
        required = "fixture-plugin>=1.0"
    roots = (source, binary.parent.parent, dataset)
    def contents():
        return {path: path.read_bytes() for root in roots for path in root.rglob("*") if path.is_file()}
    before = contents()
    monkeypatch.setattr(doctor, "current_paths", lambda: replace(checkout, runtime_root=doctor.ROOT))
    monkeypatch.setattr(sys, "argv", ["doctor", "--json", "--integration", "lerobot",
        "--lerobot-python", str(binary), "--lerobot-source", str(source),
        "--lerobot-plugin", required, "--lerobot-replay-dataset", str(dataset)])
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(socket, "socket", forbidden)
    original_import = builtins.__import__
    def guarded(name, *args, **kwargs):
        if name.split(".")[0] in {"lerobot", "fixture_plugin", "pyarrow", "pyrealsense2"}:
            forbidden()
        return original_import(name, *args, **kwargs)
    monkeypatch.setattr(builtins, "__import__", guarded)
    assert doctor.main() == (0 if ok else 1)
    text = capsys.readouterr().out
    assert contents() == before
    report = json.loads(text)
    rows = {row["name"]: row for row in report["results"] if row["category"] == "lerobot"}
    assert report["ok"] is ok
    if not ok:
        expected_failure = {
            "origin": "LeRobot editable origin", "secret_origin": "LeRobot editable origin",
            "wrong_plugin": "LeRobot plugin fixture-plugin", "missing_python": "LeRobot Python",
            "v3": "Managed replay dataset version", "invalid_pin": "LeRobot plugin pin",
            "local_variant": "LeRobot plugin fixture-plugin", "bad_origin": "LeRobot editable origin",
        }.get(case, "LeRobot source version")
        assert rows[expected_failure]["level"] == "fail"
    assert "private-pass" not in text and "secret-path" not in text
    if ok:
        assert rows["LeRobot source version"]["level"] == "ok"
        assert rows["LeRobot editable origin"]["level"] == "ok"
        assert rows["LeRobot plugin fixture-plugin"]["level"] == "ok"
        assert rows["Managed replay dataset version"]["level"] == "ok"
        assert rows["LeRobot runtime readiness"]["status"] == "unverified"


def test_detail_selectors_require_explicit_lerobot_selection(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["doctor","--core-only","--lerobot-python","/unused/bin/python"])
    with pytest.raises(SystemExit) as exc:
        doctor.main()
    assert exc.value.code == 2
