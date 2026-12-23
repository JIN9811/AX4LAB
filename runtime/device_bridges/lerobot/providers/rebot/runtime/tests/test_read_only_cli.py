"""Exercise argument routing only, never dispatch live diagnostics or commands."""
import importlib.util
from pathlib import Path
from unittest.mock import Mock
import sys

import pytest


@pytest.mark.parametrize("program, action", [("planning", "logs"), ("physical", "logs"), ("physical", "status")])
def test_diagnostics_do_not_require_control_lock(program, action, monkeypatch, tmp_path):
    path = Path(__file__).parents[1] / "tools" / (program + ".py")
    spec = importlib.util.spec_from_file_location(program + "_cli", path)
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    monkeypatch.setattr(sys, "argv", [program, action])
    monkeypatch.setattr(cli, "RUNTIME", tmp_path / "state")
    monkeypatch.setattr(cli.subprocess, "run", Mock(side_effect=AssertionError("no external commands")))
    report = Mock()
    if program == "planning":
        monkeypatch.setattr(cli.Manager, action, report)
        monkeypatch.setattr(cli, "lifecycle_lock", Mock(side_effect=AssertionError("locked")))
    else:
        monkeypatch.setattr(cli, "status", Mock())
        monkeypatch.setattr(cli, "container", lambda: None)
        monkeypatch.setattr(cli, "run", report)
        for key in ("LOG", "WEB_LOG", "BRIDGE_LOG", "NATIVE_RUNTIME"):
            monkeypatch.setattr(cli, key, tmp_path / key)
        monkeypatch.setattr(cli.fcntl, "flock", Mock(side_effect=AssertionError("locked")))
    cli.main()
    report.assert_called_once()
    assert not cli.RUNTIME.exists()


@pytest.mark.parametrize("action", ["status", "start", "stop", "resume"])
def test_planning_owner_check_and_commands_remain_serialized(action, monkeypatch, tmp_path):
    path = Path(__file__).parents[1] / "tools/planning.py"
    spec = importlib.util.spec_from_file_location("planning_cli", path)
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    monkeypatch.setattr(sys, "argv", ["planning", action])
    monkeypatch.setattr(cli, "RUNTIME", tmp_path / "state")
    monkeypatch.setattr(cli.subprocess, "run", Mock(side_effect=AssertionError("no external commands")))
    monkeypatch.setattr(cli, "lifecycle_lock", Mock(side_effect=BlockingIOError("busy")))
    manager = Mock(side_effect=AssertionError("must not dispatch"))
    monkeypatch.setattr(cli, "Manager", manager)
    with pytest.raises(BlockingIOError, match="busy"):
        cli.main()
    manager.assert_not_called()
