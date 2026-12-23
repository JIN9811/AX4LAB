"""Read-only QM100T diagnostics; compare measurements, never infer motion readiness."""
from http.client import HTTPException
import time

from grasp_lifecycle import read_json

from rebot_vr_mock.utm_live import (GapState, REFERENCE_GAP_MM, UTMSerialClient,
                                    checked_gap, displacement, fresh_timestamp)
from rebot_vr_mock.workcell_live import finite


def _serial(runtime):
    result = dict(state='unavailable', measurement_fresh=False, gap_mm=None)
    try:
        sample = UTMSerialClient('http://127.0.0.1:7861').read()
        now = time.time()
        result.update(state=sample['state'] if isinstance(sample['state'], str) else 'unknown',
                      profile_id=sample['profile_id'])
        profile, _ = displacement(sample, now)
        measurement = sample['measurement']
        result.update(measurement_fresh=True, age_s=now-measurement['received_at'],
                      disp2_mm=measurement['values']['disp2'])
        state = GapState.load(runtime/'utm-live/domain-73.json', REFERENCE_GAP_MM)
        result.update(mode=state.mode, reference='saved' if profile in state.references else 'default')
        state.observe(sample, now=now)
        if state.source == 'serial':
            result['gap_mm'] = state.gap
        elif state.error:
            result['error'] = state.error
    except (HTTPException, OSError, ValueError, KeyError, TypeError, OverflowError) as exc:
        result['error'] = str(exc)
    return result


def _scene_gap(value):
    try:
        return checked_gap(value)
    except (ValueError, OverflowError):
        return None


def _scene(runtime):
    cache = read_json(runtime/'workcell-scene/live.json')
    utm = cache.get('utm')
    if not isinstance(utm, dict):
        utm = {}
    now = time.time()
    age = now-cache['timestamp'] if finite(cache.get('timestamp')) else None
    labels = {k: utm.get(k) if isinstance(utm.get(k), str) else None
              for k in ('profile_id', 'mode', 'gap_source')}
    return dict(cache_fresh=age is not None and 0 <= age < 5, age_s=age,
                **labels, applied=utm.get('applied') is True, gap_mm=_scene_gap(utm.get('gap_mm')),
                requested_gap_mm=_scene_gap(utm.get('requested_gap_mm')),
                sample_fresh=utm.get('serial_connected') is True
                and fresh_timestamp(utm.get('serial_received_at'), now))


def _comparison(serial, scene):
    if not serial['measurement_fresh']:
        return 'no_live_measurement'
    if not scene['cache_fresh']:
        return 'stale_scene' if scene['age_s'] is not None else 'missing_scene'
    if not scene['applied'] or scene['gap_mm'] is None:
        return 'unapplied'
    if serial.get('mode') == 'manual' or scene['mode'] == 'manual':
        return 'manual'
    if serial['gap_mm'] is None:
        return 'no_live_gap'
    if not scene['sample_fresh'] or scene['mode'] != 'serial' or scene['gap_source'] != 'serial':
        return 'retained_scene_gap'
    if serial['profile_id'] != scene['profile_id']:
        return 'profile_mismatch'
    if serial['gap_mm'] != scene['gap_mm']:
        return 'gap_mismatch'
    return 'same_gap' if scene['requested_gap_mm'] == scene['gap_mm'] else 'pending_scene_gap'


def utm_status(root):
    runtime = root/'.runtime'
    serial, scene = _serial(runtime), _scene(runtime)
    return dict(serial=serial, moveit_scene=scene, comparison=_comparison(serial, scene))
