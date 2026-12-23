"""Operator-facing names, renamed together on 2026-10-13.

These names changed; controller-to-physical-arm connections did not.
USB serials remain adapter identities, independent of can0/can1 enumeration.
"""
import json
from pathlib import Path
import re

SIDE_SCHEMA = 'operator_left_right_v2'
DEFAULT_SERIALS = {'left': '0044003E4646570E20323433',
                   'right': '002A00174346570220333833'}
CONTROLLER_TO_ARM = {'left': 'left', 'right': 'right'}


def validate_pair(pair):
    if (not isinstance(pair, dict) or pair.keys() != DEFAULT_SERIALS.keys() or
            not all(isinstance(s, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}', s)
                    for s in pair.values()) or pair['left'] == pair['right']):
        raise ValueError('Expected two distinct left/right USB serials')
    if any(serial in DEFAULT_SERIALS.values() and serial != DEFAULT_SERIALS[side]
           for side, serial in pair.items()):
        raise ValueError('RS CAN serial registered to the opposite arm')
    return {side: pair[side] for side in DEFAULT_SERIALS}


def read_json(path):
    def unique(fields):
        record = dict(fields)
        if len(record) != len(fields):
            raise ValueError(f'{path.name}: duplicate key')
        return record
    return json.loads(path.read_text(), object_pairs_hook=unique)


def load_pair(root):
    path = Path(root) / '.runtime/rs-can.json'
    try:
        return validate_pair(read_json(path))
    except FileNotFoundError:
        if path.is_symlink():
            raise ValueError('Unresolved RS CAN profile') from None
        return DEFAULT_SERIALS.copy()


def __getattr__(name):
    # Read only for adapter consumers. Status/shutdown can import SIDE_SCHEMA
    # even with a broken profile. Owners retain a process-lifetime snapshot.
    if name != 'ADAPTER_SERIALS':
        raise AttributeError(name)
    global ADAPTER_SERIALS
    ADAPTER_SERIALS = load_pair(Path(__file__).resolve().parents[3])
    return ADAPTER_SERIALS
