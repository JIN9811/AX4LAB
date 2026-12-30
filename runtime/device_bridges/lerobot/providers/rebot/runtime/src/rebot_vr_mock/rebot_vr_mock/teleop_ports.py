"""Resolve the host's paired StarArm sockets and RS adapters without opening devices."""
import json
from pathlib import Path
import re

from .hardware_observation import resolve_channels
from .side_identity import ADAPTER_SERIALS


PORT_FILE = Path(__file__).resolve().parents[3] / ".runtime/stararm-ports.json"


def resolve_teleop_ports(leaders, followers, *, port_file=PORT_FILE, net_root=Path("/sys/class/net")):
    """Legacy numbered names follow the installation. Explicit custom links are left alone."""
    if not port_file.is_file():
        return leaders, followers
    saved = json.loads(port_file.read_text())
    serial = {}
    for side, port in leaders.items():
        if port == "auto" or re.fullmatch(r"/dev/ttyUSB\d+", port) or port == saved[side]:
            # An unplugged socket stays missing. Never substitute a different instrument.
            stable = Path(saved[side])
            serial[side] = str(stable.resolve()) if stable.exists() else str(stable)
        else:
            serial[side] = port
    channels = followers
    if all(port == "auto" or re.fullmatch(r"can\d+", port) for port in followers.values()):
        channels = resolve_channels(ADAPTER_SERIALS, net_root)
    return serial, channels
