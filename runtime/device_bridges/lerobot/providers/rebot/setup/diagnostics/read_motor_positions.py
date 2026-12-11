"""Reproduce the 2026-10-08 read-only RS motor test. Does not enable motors."""
import argparse
import json
import math
import time
from pathlib import Path

from motorbridge import Controller
from lerobot.robots.rebot_b601_follower.motor_family import RS_PROFILE

p = argparse.ArgumentParser(description=__doc__)
p.add_argument('--channel', required=True)
p.add_argument('--expected-serial', required=True)
a = p.parse_args()
usb_device = (Path('/sys/class/net') / a.channel / 'device').resolve().parent
actual = (usb_device / 'serial').read_text().strip()
if actual != a.expected_serial:
    raise SystemExit(f'Wrong adapter: expected {a.expected_serial}, found {actual}')
ctrl = Controller(channel=a.channel)
handles = []
try:
    for name, (mid, host) in RS_PROFILE.motor_can_ids.items():
        motor = ctrl.add_robstride_motor(mid, host, RS_PROFILE.motor_models[name])
        handles.append(motor)
        values = []
        for _ in range(3):
            value = motor.robstride_get_param_f32(0x7019, 500)
            if not math.isfinite(value):
                raise RuntimeError(f'Invalid position for motor {mid}: {value}')
            values.append(value)
            time.sleep(.03)
        print(json.dumps({'name': name, 'motor_id': mid, 'position_rad_samples': values}), flush=True)
finally:
    try:
        ctrl.close_bus()
    finally:
        for motor in handles:
            motor.close()
        ctrl.close()
