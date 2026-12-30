"""Share the station's calibrated RS gripper travel with native LeRobot."""

import time
from pathlib import Path

from .gripper_coordinates import continuous_opening
from .gripper_turn_reference import (
    same_native_turn, load_turn_reference, save_turn_samples,
)
from .gripper_width import LEGACY_OPEN_RAD, travel_profile
from .side_identity import ADAPTER_SERIALS


class TeleopGripper:
    """Track physical opening in radians. Only the LeRobot boundary uses 0..270 degrees."""

    def __init__(self, side, profile, status_path):
        self.side = side
        self.zero, self.travel = profile
        self.scale = self.travel / LEGACY_OPEN_RAD
        self.status_path = status_path
        self.sample = None
        self.anchor = None

    def reset(self):
        anchors = load_turn_reference(self.status_path, ADAPTER_SERIALS,
                                      {self.side: (self.zero, self.travel)})
        self.anchor = anchors.get(self.side)
        self.sample = None

    def opening(self, native):
        previous = None
        if self.sample is not None:
            previous = self.sample['opening_rad']
        elif self.anchor and same_native_turn(self.side, native, self.anchor.native,
                                              self.anchor.opening, (self.zero, self.travel)):
            previous = self.anchor.opening
        value = continuous_opening(native, self.zero, self.travel, previous)
        self.sample = dict(native_rad=native, opening_rad=value, zero_native_rad=self.zero,
                           open_travel_rad=self.travel, timestamp=time.time())
        return value

    def save(self):
        if self.sample:
            save_turn_samples(self.status_path, ADAPTER_SERIALS, {self.side: self.sample})


def station_gripper(side, channel, state_root, net_root=Path('/sys/class/net')):
    """Apply a profile only to the matching USB-CAN adapter."""
    if not state_root or not channel.startswith('can'):
        return None
    serial = (net_root / channel / 'device').resolve().parent / 'serial'
    if not serial.is_file() or serial.read_text().strip() != ADAPTER_SERIALS[side]:
        return None
    profile = travel_profile(side)
    if profile is None:
        return None
    path = Path(state_root).expanduser() / 'hardware-sink-status.json'
    return TeleopGripper(side, profile, path)
