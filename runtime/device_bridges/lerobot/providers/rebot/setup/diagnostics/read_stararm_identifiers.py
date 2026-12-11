"""Read Fashion Star registers 6/7/8 without changing IDs or motion settings.
Protocol: https://fashionstar.com.hk/wiki/protocols/servo/uart-rs485/
Register 8: https://fashionstar.com.hk/wiki/sdk/servo/stm32f407-sdk/
"""
import argparse
import json
import time

import serial


def read_data(bus, servo_id, address):
    bus.reset_input_buffer()
    packet = bytes([0x12, 0x4c, 3, 2, servo_id, address])
    packet += bytes([sum(packet) & 255])
    bus.write(packet)
    bus.flush()
    header = bus.read(4)
    if len(header) != 4 or header[:3] != bytes([5, 28, 3]):
        raise RuntimeError('Invalid response header: ' + header.hex())
    payload = bus.read(header[3] + 1)
    response = header + payload
    if len(payload) != header[3] + 1 or sum(response[:-1]) & 255 != response[-1]:
        raise RuntimeError('Invalid response length/checksum: ' + response.hex())
    if payload[:2] != bytes([servo_id, address]):
        raise RuntimeError('Wrong servo/register: ' + response.hex())
    return payload[2:-1], response.hex()


p = argparse.ArgumentParser(description=__doc__)
p.add_argument('--port', required=True)
a = p.parse_args()
with serial.Serial(a.port, 1000000, timeout=.3, write_timeout=.5, exclusive=True) as bus:
    for mid in range(7):
        samples, frames = [], []
        for _ in range(3):
            data, frame = read_data(bus, mid, 8)
            if len(data) != 4:
                raise RuntimeError('Expected uint32 serial, received ' + data.hex())
            samples.append(int.from_bytes(data, 'little'))
            frames.append(frame)
            time.sleep(.01)
        model, _ = read_data(bus, mid, 6)
        firmware, _ = read_data(bus, mid, 7)
        print(json.dumps({'port': a.port, 'servo_id': mid, 'serial_samples': samples,
                          'model': int.from_bytes(model, 'little'),
                          'firmware': int.from_bytes(firmware, 'little'),
                          'raw_serial_frames': frames}), flush=True)
