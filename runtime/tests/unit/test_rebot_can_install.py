"""Host permission tests: dry-run only; never execute ip/systemctl or touch real CAN."""
import json
import os
from pathlib import Path
import shlex
import socket
import stat
import subprocess
import sys

import pytest

from scripts import doctor

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux host integration")
INSTALL = Path(__file__).resolve().parents[2] / "install"
PAIR = {"left": "Left-1", "right": "Right-2"}
TARGETS = [
    Path("/etc/ax4lab/rs-can.json"),
    Path("/etc/systemd/system/ax4lab-rs-can.socket"),
    Path("/etc/systemd/system/ax4lab-rs-can@.service"),
    Path("/usr/local/libexec/ax4lab-rs-can.py"),
    Path("/run/ax4lab-rs-can.sock"),
]


def preview(cwd, user="operator", left="Left-1", right="Right-2", flags=("--dry-run",)):
    script = INSTALL / "install_rebot_can.sh"
    assert script.is_file(), "missing optional CAN installer"
    return subprocess.run(
        ["/bin/bash", str(script), "--user", user, "--left", left, "--right", right, *flags],
        cwd=cwd, capture_output=True, text=True, timeout=5,
    )


def test_dry_run_has_no_host_changes_and_renders_only_scoped_units(tmp_path):
    def snapshot():
        return {p: p.lstat() for p in TARGETS if p.exists() or p.is_symlink()}

    before = snapshot()
    result = preview(tmp_path)
    assert result.returncode == 0, result.stderr
    assert not list(tmp_path.iterdir()) and snapshot() == before
    lines = result.stdout.splitlines()
    assert PAIR in [json.loads(line) for line in lines if line.startswith("{")]
    fields = dict(line.split("=", 1) for line in lines if "=" in line)
    assert fields["ListenStream"] == "/run/ax4lab-rs-can.sock"
    assert fields["SocketUser"] == "operator" and fields["SocketMode"] == "0600"
    assert fields["Accept"] == "yes" and fields["MaxConnections"] == "1"
    assert fields["StandardInput"] == fields["StandardOutput"] == "socket"
    assert fields["CapabilityBoundingSet"] == "CAP_NET_ADMIN"
    assert fields["NoNewPrivileges"] == "yes"
    assert int(fields["RuntimeMaxSec"]) <= 15
    runtime_command = shlex.split(fields["ExecStart"])
    assert "sudo" not in runtime_command
    assert runtime_command == ["/usr/bin/python3", "-I", "-S",
                               "/usr/local/libexec/ax4lab-rs-can.py", "operator"]


@pytest.mark.parametrize("kwargs", [
    {"user": "root"}, {"user": "op\nSocketMode=0666"}, {"left": "Right-2"},
    {"left": ""}, {"right": "untrusted;id"}, {"left": "X" * 129},
    {"flags": ()}, {"flags": ("--dry-run", "--left", "override")},
])
def test_rejects_unsafe_or_implicit_installation(tmp_path, kwargs):
    assert preview(tmp_path, **kwargs).returncode != 0


def test_environment_cannot_supply_missing_flags(tmp_path, monkeypatch):
    monkeypatch.setenv("action", "--dry-run")
    assert preview(tmp_path, flags=()).returncode != 0


def test_unprovisioned_doctor_gives_setup_instructions_offline(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Diagnostics must not connect or execute commands")

    monkeypatch.setattr(socket, "socket", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    assert "rebot_can" in doctor.INTEGRATIONS
    monkeypatch.setattr(doctor, "RS_CAN_SOCKET", Path("/nonexistent/rs-can.sock"))
    check = doctor.Doctor(integrations=["rebot_can"])
    rows = [row for row in check.run() if row["category"] == "rebot_can"]
    assert check.exit_code() == 1
    assert any(row["level"] == "fail" and "install_rebot_can.sh" in row["hint"] for row in rows)
    assert any(row["status"] == "unverified" for row in rows)


@pytest.mark.parametrize("fault", ["", "socket-mode", "operator", "helper", "root-only-helper", "allowlist"])
def test_offline_doctor_checks_installed_policy_and_ownership(tmp_path, monkeypatch, fault):
    assert "rebot_can" in doctor.INTEGRATIONS
    from install import rebot_can_service as handler

    policy = tmp_path / "rs-can.json"
    policy.write_text(json.dumps(PAIR if fault != "allowlist" else {"other": "malformed"}))
    monkeypatch.setattr(handler, "ALLOWLIST", policy)
    original = Path.lstat

    def installed(path):
        if path == TARGETS[4]:
            mode = 0o666 if fault == "socket-mode" else 0o600
            uid = os.getuid() + int(fault == "operator")
            return os.stat_result((stat.S_IFSOCK | mode, 0, 0, 1, uid, 0, 0, 0, 0, 0))
        if path in (policy, *TARGETS[1:4], tmp_path):
            mode = (stat.S_IFDIR | 0o755) if path == tmp_path else (stat.S_IFREG | 0o644)
            if path == TARGETS[3] and fault == "helper":
                mode |= 0o002
            if path == TARGETS[3] and fault == "root-only-helper":
                mode = stat.S_IFREG | 0o600
            return os.stat_result((mode, 0, 0, 1, 0, 0, 0, 0, 0, 0))
        return original(path)

    monkeypatch.setattr(Path, "lstat", installed)
    check = doctor.Doctor(integrations=["rebot_can"])
    # This case isolates the permissions checks from host package availability.
    monkeypatch.setattr(check, "resource", lambda *args, **kwargs: None)
    check.check_rebot_can()
    assert check.exit_code() == int(bool(fault)), check.results


@pytest.fixture
def service(tmp_path, monkeypatch):
    from install import rebot_can_service as handler

    policy = tmp_path / "rs-can.json"
    policy.write_text(json.dumps(PAIR))
    policy.chmod(0o644)
    monkeypatch.setattr(handler, "ALLOWLIST", policy)
    monkeypatch.setattr(handler, "NET", tmp_path / "net")
    handler.NET.mkdir()
    original = Path.lstat

    def root_owned(path):
        info = original(path)
        if path in (policy, tmp_path):
            return os.stat_result((*info[:4], 0, *info[5:]))
        return info

    monkeypatch.setattr(Path, "lstat", root_owned)
    return handler


class Adapters:
    """Minimal USB sysfs tree and iproute2 boundary; no real interface accesses."""

    def __init__(self, net):
        self.net = net
        self.links = {}
        self.writes = []
        self.add("can1", "Left-1", 4)
        self.add("can0", "Right-2", 5)

    def add(self, name, serial, index):
        path = self.net / name
        path.mkdir()
        (path / "type").write_text("280\n")
        (path / "ifindex").write_text(str(index))
        usb = self.net.parent / f"usb{index}"
        usb.mkdir()
        (usb / "interface").mkdir()
        (usb / "serial").write_text(serial + "\n")
        (usb / "idVendor").write_text("1d50\n")
        (usb / "idProduct").write_text("606f\n")
        (path / "device").symlink_to(usb / "interface")
        self.links[name] = {"ifname": name, "ifindex": index, "flags": ["NOARP"],
                            "linkinfo": {"info_kind": "can", "info_data": {"state": "STOPPED"}}}

    def up(self, name, bitrate=1000000, state="ERROR-ACTIVE"):
        self.links[name]["flags"].append("UP")
        self.links[name]["linkinfo"]["info_data"] = {
            "bittiming": {"bitrate": bitrate}, "state": state,
        }

    def run(self, args, **kwargs):
        assert args[0] == "/usr/sbin/ip" and not kwargs.get("shell") and kwargs["timeout"] <= 2
        if args[1:] == ["-json", "-details", "link", "show", "type", "can"]:
            return subprocess.CompletedProcess(args, 0, json.dumps(list(self.links.values())))
        self.writes.append(args)
        assert args[1:4] == ["link", "set", "dev"]
        assert args[5:] == ["up", "type", "can", "bitrate", "1000000"]
        self.up(args[4])
        return subprocess.CompletedProcess(args, 0, "")


@pytest.fixture
def devices(service, monkeypatch):
    adapters = Adapters(service.NET)
    monkeypatch.setattr(subprocess, "run", adapters.run)
    return adapters


def request(service, line=b'{"left":"Left-1","right":"Right-2"}\n', uid=None):
    client, server = socket.socketpair()
    with client, server:
        client.settimeout(1)
        client.sendall(line)
        client.shutdown(socket.SHUT_WR)
        service.serve(server, os.getuid() if uid is None else uid)
        reply = client.recv(1024)
    assert reply.endswith(b"\n") and reply.count(b"\n") == 1
    return json.loads(reply)


def test_only_raises_registered_down_adapter_after_port_swap(service, devices):
    devices.up("can0")
    devices.add("can2", "Unrelated", 6)
    assert request(service) == {"ok": True, "error": ""}
    assert request(service) == {"ok": True, "error": ""}
    assert devices.writes == [["/usr/sbin/ip", "link", "set", "dev", "can1", "up",
                               "type", "can", "bitrate", "1000000"]]


@pytest.mark.parametrize("changed", [True, False])
def test_cold_start_verifies_both_links_after_second_activation(service, devices, monkeypatch, changed):
    def run(args, **kwargs):
        result = devices.run(args, **kwargs)
        if changed and len(devices.writes) == 2 and args[1] == "link":
            devices.up("can1", state="BUS-OFF")
        return result

    monkeypatch.setattr(subprocess, "run", run)
    assert request(service)["ok"] is not changed
    assert [args[4] for args in devices.writes] == ["can1", "can0"]


@pytest.mark.parametrize("line", [
    b'{"left":"Right-2","right":"Left-1"}\n', b'{"left":"Left-1","right":"Left-1"}\n',
    b'{"left":"Left-1","right":"Right-2","command":"anything"}\n',
    b'{"left":"evil","left":"Left-1","right":"Right-2"}\n',
    b'{"left":"Left-1","right":"Right-2"}', b" " * 513 + b"{}\n", b"bad\n",
])
def test_disallows_submitted_commands_wrong_pairs_and_malformed_requests(service, devices, line):
    reply = request(service, line)
    assert reply["ok"] is False and reply["error"] and not devices.writes


def test_rejects_another_uid_even_if_socket_mode_were_relaxed(service, devices):
    assert not request(service, uid=os.getuid() + 1)["ok"]
    assert not devices.writes


@pytest.mark.parametrize("case", [
    "missing", "duplicate", "non-usb", "vcan", "wrong-speed", "bus-off", "unsafe-policy", "stale",
])
def test_preflights_entire_pair_before_any_link_changes(service, devices, case):
    if case == "missing":
        del devices.links["can0"]
    if case == "duplicate":
        devices.add("renamed", "Right-2", 6)
    if case == "non-usb":
        (devices.net.parent / "usb5/idVendor").unlink()
    if case == "vcan":
        devices.links["can0"]["linkinfo"]["info_kind"] = "vcan"
    if case == "wrong-speed":
        devices.up("can0", bitrate=500000)
    if case == "bus-off":
        devices.up("can0", state="BUS-OFF")
    if case == "unsafe-policy":
        service.ALLOWLIST.chmod(0o666)
    if case == "stale":
        devices.links["can0"]["ifindex"] = 7
    assert not request(service)["ok"]
    assert not devices.writes


@pytest.mark.parametrize("failure", ["renumbered", "silent-failure", "command-failed"])
def test_stops_after_failed_first_activation_without_rollback_or_reset(service, devices, monkeypatch, failure):
    def change(args, **kwargs):
        if args[1] == "link" and failure == "command-failed":
            devices.writes.append(args)
            raise subprocess.CalledProcessError(1, args)
        result = devices.run(args, **kwargs)
        if args[1] == "link":
            if failure == "renumbered":
                (devices.net.parent / "usb4/serial").write_text("Another")
            else:
                devices.up("can1", bitrate=500000)
        return result

    monkeypatch.setattr(subprocess, "run", change)
    assert not request(service)["ok"]
    assert len(devices.writes) == 1
