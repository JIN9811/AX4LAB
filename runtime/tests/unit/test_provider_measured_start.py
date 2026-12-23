"""Measured-reader lifecycle tests. No system processes, hardware, or service connections."""
import json
import os
from pathlib import Path
from types import SimpleNamespace as NS
import time
from urllib.error import URLError
from unittest.mock import Mock
import pytest
from device_bridges.lerobot import owner_status, saved_runs, task_console
from device_bridges.lerobot.providers.rebot import provider as module
from experiments.workcell import Workcell

pytestmark = pytest.mark.usefixtures("handoff_no_external")


@pytest.fixture
def reader(tmp_path, monkeypatch):
    t = time.time()
    root = tmp_path
    life = dict(phase="stopped", owned={}, timestamp=t-30, error="")
    folder = root / ".runtime/planning"
    folder.mkdir(parents=True)
    paths = NS(state_root=root, runtime_root=root, workcell_root=root)
    provider = module.RebotProvider(paths=paths)
    cell = Workcell(tmp_path/"memory")
    monkeypatch.setattr(task_console, "_workcell", lambda: cell)
    monkeypatch.setattr(module, "urlopen", Mock(side_effect=URLError("offline fixture")))
    pid = 87130
    pair = dict(left="L", right="R")
    owner = dict(owner="registered_controller", controller_pid=pid, joint_samples=14, fault="")
    monkeypatch.setattr(provider, "can_status", lambda:dict(ready=True, pair=pair))
    monkeypatch.setattr(owner_status, "controller", lambda *_:owner)
    link = dict(phase="measured_ready", restored=True, recovered_at=t-3, samples=2)
    history = dict(link, fault="HOLD handoff required for running motors")
    saved = dict(last_link_recovery=history, timestamp=t-2, fault="", side_errors={},
                 first_fault_timing={}, released_sides=[], off_unconfirmed=[])
    data = dict(saved, enabled=False, pid=pid, tracking=dict(left=False, right=False),
                timestamp=t, controller_running=True, input_source="direct", manual_enable=True,
                planning_support=True, hold_requested=True, teaching_rearm=False,
                teaching={s:dict(phase="IDLE") for s in pair}, references=0, link_recovery=link,
                local_trajectory=False, startup_reset_result="", recovery=dict(busy=False, phase="IDLE"),
                motor_fault_incident=None, adapter_serials=pair, raw={s:[0.002]*7 for s in pair},
                support_torque={}, commanded_velocity={}, last_submitted_arm_rad={}, local_trajectories={},
                last_accepted_reference_rad={}, feedback_errors={})
    info = dict(container_running=False, motor_pids=[pid], status_age_s=.1, lifecycle=life,
                link_recovery=link, enabled=False, hold_requested=True, tracking=data["tracking"], fault="",
                off_unconfirmed=[], released_sides=[], feedback_errors={}, side_errors={}, teaching_rearm=False)
    def write():
        for path, obj in ((folder/"services.json", life), (root/"hardware-sink-status.json", data),
                          (root/"motor-control-state.json", saved)):
            path.write_text(json.dumps(obj))
    write()
    argv = ["python", "-u", str(root/"tools/hardware_sink.py"), "--drive", "--manual-enable",
            "--measured-start", "--gravity-compensation", "--preserve-planning-support", "--input-source", "direct",
            "--status-file", str(root/"hardware-sink-status.json"), "--can-lock", str(root/"can-owner.lock"),
            "--state-file", str(root/"motor-control-state.json")]
    proc = Path("/proc", str(pid))
    started = [int((time.clock_gettime(time.CLOCK_BOOTTIME)-10)*os.sysconf("SC_CLK_TCK"))]
    read_bytes, read_text = Path.read_bytes, Path.read_text
    monkeypatch.setattr(Path, "read_bytes", lambda p: ("\0".join(argv)+"\0").encode()
                        if p == proc/"cmdline" else read_bytes(p))
    monkeypatch.setattr(Path, "read_text", lambda p, *a, **kw: "(reader) " + "0 "*19 + str(started[0])
                        if p == proc/"stat" else read_text(p,*a,**kw))
    calls = []
    def action(service, operation, payload):
        assert service == "planning"
        calls.append(operation)
        if operation == "status":
            assert not payload
            return dict(success=True, output=json.dumps(info))
        assert operation == "start"
        assert payload == dict(mode="planning", auto_reset_errors=False, headless=True)
        return dict(success=True)
    monkeypatch.setattr(provider, "service_action", action)
    return NS(**locals())


def start(reader):
    with saved_runs.startup_scope("run", "planning", lambda:None):
        return saved_runs.prepare_service(reader.provider, dict(
            service_id="planning", run_id="run", confirm_live_execute=True))


@pytest.mark.parametrize("life", ["stopped", "startup_failed"])
def test_fresh_measured_reader_can_request_one_reviewed_start(reader, life):
    reader.life.update(phase=life)
    reader.write()
    services = reader.provider.service_status()["services"]
    assert services["controller"]["measured_start_pending"] is True
    assert services["controller"]["interrupted"] is True and services["controller"]["enabled"] is False
    assert reader.calls == ["status"]
    with pytest.raises(PermissionError):
        saved_runs.prepare_service(reader.provider, dict(service_id="planning",run_id="run",confirm_live_execute=True))
    assert start(reader) == dict(success=True,service="planning")
    assert reader.calls == ["status", "status", "start"]
    assert reader.cell.occupied() == []


@pytest.mark.parametrize("change", [
    "cmd", "reset", "lock", "other_pid", "reused_pid", "different_owner", "stale_heartbeat",
    "phase", "new_failure", "container", "extra_pid", "lost_owner", "ownership", "receipt", "saved_fault",
    "current_fault", "partial", "posture", "nan", "tracking", "busy", "manual", "off_unconfirmed",
    "feedback", "motion", "worker", "already_enabled", "status_error"])
def test_cached_marker_never_grants_start_when_reader_changes(reader, monkeypatch, change):
    s = reader
    previous = s.provider.service_status()
    assert previous["services"]["controller"]["measured_start_pending"]
    # A caller may have retained a positive view. Dispatch must read its own evidence.
    monkeypatch.setattr(s.provider,"service_status",lambda:previous)
    if change == "cmd": s.argv.remove("--measured-start")
    if change == "reset": s.argv.append("--startup-reset-if-off")
    if change == "lock": s.argv[-1] = "foreign.lock"
    if change == "other_pid": s.info["motor_pids"] = [123]
    if change == "reused_pid": s.started[0] += 10 * os.sysconf("SC_CLK_TCK")
    if change == "different_owner": s.owner["controller_pid"] = 123
    if change == "stale_heartbeat": s.data["timestamp"] -= 5
    if change == "phase": s.life["phase"] = "starting"
    if change == "new_failure": s.life.update(phase="startup_failed",timestamp=s.t-1)
    if change == "container": s.info["container_running"] = True
    if change == "lost_owner": s.info["motor_pids"] = []
    if change == "extra_pid": s.info["motor_pids"].append(123)
    if change == "ownership": s.life["owned"] = {"gateway": {"pid":123}}
    if change == "receipt": s.history["recovered_at"] = s.t-1
    if change == "saved_fault": s.saved["fault"] = "pending"
    if change == "current_fault": s.data["fault"] = "pending"
    if change == "partial": s.data["raw"]["left"].pop()
    if change == "posture": s.data["raw"]["left"][1] = .7
    if change == "nan": s.data["raw"]["right"][6] = float("nan")
    if change == "tracking": s.data["tracking"]["left"] = True
    if change == "busy": s.data["recovery"]["busy"] = True
    if change == "manual": s.data["manual_enable"] = False
    if change == "off_unconfirmed": s.data["off_unconfirmed"] = ["right"]
    if change == "feedback": s.data["feedback_errors"] = {"left":"pending"}
    if change == "motion": s.data["last_accepted_reference_rad"] = {"left":[0]*6}
    if change == "already_enabled": s.data["enabled"] = True
    if change == "status_error": s.info["side_errors"] = {"left":"pending"}
    if change == "worker":
        d = s.root/".runtime/grasp-search"
        d.mkdir()
        (d/"status.json").write_text(json.dumps(dict(timestamp=s.t, busy=True)))
    s.write()
    result = start(s)
    assert result["not_dispatched"] is True and result["success"] is False
    assert s.calls == ["status","status"] and s.cell.occupied() == []
