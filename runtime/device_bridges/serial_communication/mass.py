"""Bounded, read-only tare/gross evidence from the existing serial owner."""
from copy import deepcopy
import math
import time


def received_mass(profile, session, selection, *, synthetic):
    expected = {'profile_id', 'session_id', 'revision', 'tare', 'gross', 'tolerance_kg'}
    if set(selection) != expected or profile['module_id'] != 'cas_mwii_plus':
        raise ValueError('CAS measurement selection is incomplete or unsupported')
    if (session.state != 'connected' or selection['session_id'] != session.id
            or type(selection['revision']) is not int
            or selection['revision'] != profile['revision'] or profile['revision'] != session.profile['revision']):
        raise ValueError('CAS connection or saved revision changed')
    tolerance = selection['tolerance_kg']
    if type(tolerance) not in (int, float) or not math.isfinite(tolerance) or tolerance <= 0:
        raise ValueError('A finite positive reviewed stability tolerance in kg is required')
    windows = [selection['tare'], selection['gross']]
    for window in windows:
        if (not isinstance(window, list) or not 3 <= len(window) <= 12
                or any(type(n) is not int or n <= 0 for n in window) or window != sorted(set(window))):
            raise ValueError('Select 3–12 ordered distinct received measurements per window')
    if windows[0][-1] >= windows[1][0]:
        raise ValueError('Gross measurements must follow the tare window')
    wanted = set(windows[0] + windows[1])
    # Copy only the selected frames, not the owner's entire bounded history.
    rows = {r['sequence']: deepcopy(r) for r in session.history if r['kind'] == 'measurement' and r['sequence'] in wanted}
    if set(rows) != wanted:
        raise ValueError('Selected measurements are missing or expired from owner history')
    now = time.time()
    factors = {'kg': 1., 'g': .001, 'mg': .000001}
    means = []
    for window in windows:
        actual = [r['sequence'] for r in session.history if r['kind'] == 'measurement' and window[0] <= r['sequence'] <= window[-1]]
        if actual != window:
            raise ValueError('A stability window cannot omit intervening measurements')
        values = []
        for seq in window:
            row = rows[seq]
            value, unit = row.get('values', {}).get('weight'), row.get('units', {}).get('weight')
            if (not row.get('valid') or row.get('stable') is False or unit not in factors
                    or type(value) not in (int, float) or not math.isfinite(value) or value < 0
                    or not 0 <= now - row['received_at'] <= profile['settings']['stale_after_s']):
                raise ValueError('CAS mass needs valid, fresh readings with explicit mass units')
            values.append(value * factors[unit])
        if max(values) - min(values) > tolerance:
            raise ValueError('CAS mass window is unstable')
        means.append(math.fsum(values) / len(values))
    net = means[1] - means[0]
    if not math.isfinite(net) or net <= 0:
        raise ValueError('Tare-corrected specimen mass must be positive')
    return {'schema': 'ax4lab.cas_mass_window.v1', 'selection': deepcopy(selection),
            'captured_at': now, 'unit': 'kg', 'net_kg': net, 'tare_kg': means[0], 'gross_kg': means[1],
            'stability': 'observed_range_not_device_stability_flag',
            'source': 'synthetic' if synthetic else 'received', 'samples': [rows[n] for n in sorted(rows)]}
