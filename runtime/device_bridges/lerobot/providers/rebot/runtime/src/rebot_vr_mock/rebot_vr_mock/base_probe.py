"""Bounds for the explicitly authorized, single-base-joint diagnostic."""
import math


def target_at(seconds, start):
    if not math.isfinite(seconds) or not math.isfinite(start):
        raise ValueError('Finite inputs required')
    # 10 s out, 2 s hold, 10 s return, 2 s settle; 30 degrees total.
    distance = min(10., max(0., seconds)) if seconds < 12. else max(0., 22.-seconds)
    return start + math.radians(3)*distance


def validate_feedback(q, target, start, age, fault):
    if not all(math.isfinite(x) for x in (q, target, start, age)):
        raise RuntimeError('Nonfinite feedback')
    if age > .1 or age < 0 or fault:
        raise RuntimeError(f'Feedback stale/fault: age={age}, fault={fault}')
    if abs(q-start) > math.radians(32) or abs(q-target) > math.radians(5) or abs(q)>2.8:
        raise RuntimeError(f'Position/tracking bound exceeded: q={q}, target={target}')


def parse_probe_args(argv=None):
    import argparse
    from pathlib import Path
    parser=argparse.ArgumentParser(description='Single base joint +30 degree return diagnostic')
    choice=parser.add_mutually_exclusive_group(required=True)
    choice.add_argument('--execute-left-30-return',dest='side',action='store_const',const='left')
    choice.add_argument('--execute-right-30-return',dest='side',action='store_const',const='right')
    parser.add_argument('--output',type=Path,required=True)
    return parser.parse_args(argv)
