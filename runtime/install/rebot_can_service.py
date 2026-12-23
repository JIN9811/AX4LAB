"""Single systemd-accepted socket. Installed independently of the app and its venv."""
import json
from pathlib import Path
import pwd
import re
import socket
import stat
import struct
import subprocess
import sys

ALLOWLIST = Path("/etc/ax4lab/rs-can.json")
NET = Path("/sys/class/net")
IP = "/usr/sbin/ip"


class Refused(ValueError):
    """Only fixed, non-sensitive reasons are returned to the caller."""


def parse_pair(data):
    def unique(items):
        if len(items) != len(dict(items)):
            raise Refused("Duplicate fields")
        return dict(items)

    pair = json.loads(data, object_pairs_hook=unique)
    if (not isinstance(pair, dict) or set(pair) != {"left", "right"}
            or pair["left"] == pair["right"]
            or not all(isinstance(s, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", s)
                       for s in pair.values())):
        raise Refused("Expected distinct left and right USB serials")
    return pair


def allowlist():
    for path, kind in ((ALLOWLIST.parent, stat.S_ISDIR), (ALLOWLIST, stat.S_ISREG)):
        info = path.lstat()
        if info.st_uid or not kind(info.st_mode) or info.st_mode & 0o022:
            raise Refused("Unsafe RS CAN policy permissions")
    return parse_pair(ALLOWLIST.read_bytes())


def ip(*args):
    return subprocess.run([IP, *args], check=True, timeout=1, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, env={"LC_ALL": "C"}).stdout


def inspect_links(pair):
    """Join physical USB devices to the same netlink ifindices; never trust client names."""
    rows = json.loads(ip("-json", "-details", "link", "show", "type", "can"))
    links = {row["ifname"]: row for row in rows}
    mapping = {}
    up = set()
    for dev in NET.iterdir():
        if (dev / "type").read_text().strip() != "280":  # ARPHRD_CAN
            continue
        usb = (dev / "device").resolve().parent
        if not (usb / "serial").is_file():
            continue
        serial = (usb / "serial").read_text().rstrip("\n")
        if serial not in pair.values():
            continue
        name = dev.name
        if (serial in mapping or not re.fullmatch(r"can[0-9]+", name)
                or not all((usb / key).is_file() for key in ("idVendor", "idProduct"))):
            raise Refused("Ambiguous or unsupported USB-CAN adapter")
        row = links.get(name)
        index = int((dev / "ifindex").read_text())
        if (not row or row["ifindex"] != index or row["linkinfo"]["info_kind"] != "can"
                or not isinstance(row["flags"], list)):
            raise Refused("Physical CAN adapter changed during discovery")
        mapping[serial] = (name, index)
        data = row["linkinfo"]["info_data"]
        if "UP" in row["flags"]:
            bitrate = data.get("bittiming", {}).get("bitrate", data.get("bittiming_bitrate"))
            if bitrate != 1000000 or data["state"] != "ERROR-ACTIVE":
                raise Refused("Active CAN link has an unexpected bitrate or bus state")
            up.add(serial)
        elif data["state"] != "STOPPED":
            raise Refused("CAN link is not stopped")
    if set(mapping) != set(pair.values()):
        raise Refused("Both registered USB-CAN adapters are required")
    return mapping, up


def activate(pair):
    if pair != allowlist():
        raise Refused("RS CAN pair not registered by administrator")
    mapping, up = inspect_links(pair)
    for serial in (pair["left"], pair["right"]):
        if serial not in up:
            ip("link", "set", "dev", mapping[serial][0], "up", "type", "can", "bitrate", "1000000")
            observed, active = inspect_links(pair)
            if observed != mapping or not (up | {serial}) <= active:
                raise Refused("RS CAN mapping or state changed during activation")
            up = active


def serve(conn, operator_uid):
    conn.settimeout(2)
    error = ""
    try:
        # A socket's Unix owner can chmod it. Verify the actual peer as well.
        _, uid, _ = struct.unpack("iII", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        if uid != operator_uid:
            raise Refused("Wrong operator")
        with conn.makefile("rb") as stream:
            line = stream.readline(513)
        if len(line) > 512 or not line.endswith(b"\n"):
            raise Refused("Expected one short JSON line")
        activate(parse_pair(line))
    except Refused as exc:
        error = str(exc)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError):
        error = "RS CAN request, policy or link verification failed"
    conn.sendall((json.dumps({"ok": not error, "error": error}) + "\n").encode())


if __name__ == "__main__":
    with socket.socket(fileno=0) as connection:
        serve(connection, pwd.getpwnam(sys.argv[1]).pw_uid)
