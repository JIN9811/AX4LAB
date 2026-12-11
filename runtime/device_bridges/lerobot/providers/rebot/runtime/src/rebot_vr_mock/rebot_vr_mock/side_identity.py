"""Operator-facing names, renamed together on 2026-10-13.

These names changed; controller-to-physical-arm connections did not.
USB serials remain adapter identities, independent of can0/can1 enumeration.
"""
SIDE_SCHEMA = 'operator_left_right_v2'
ADAPTER_SERIALS = {'left': '0044003E4646570E20323433',
                   'right': '002A00174346570220333833'}
CONTROLLER_TO_ARM = {'left': 'left', 'right': 'right'}
