"""Commit independently observed bed heights through the AX4LAB checked writer."""
import copy
import json
import time
import urllib.error
import urllib.request

from grasp_search_surfaces import PRINTERS, read_json
from rebot_vr_mock.ax4lab_layout import scene_revisions


URL = 'http://127.0.0.1:8795/api/layout'


def bed_patch(layout, reading, now):
    if (not 0 <= now-reading.get('timestamp', 0) <= 5
            or (reading.get('layout_revision'), reading.get('bed_revision', 0)) != scene_revisions(layout)):
        raise ValueError('Fresh bed measurements for the current layout and bed revision are required')
    measured = reading.get('observed_bed_down_mm', {})
    if not measured or not set(measured) <= set(PRINTERS):
        raise ValueError('No printer bed has a confirmed depth observation')
    patched = copy.deepcopy(layout)
    changes = {}
    for entity in patched['entities']:
        name = entity['id']
        if name in measured:
            value = measured[name]
            if type(value) not in (int, float) or not 0 <= value <= 260:
                raise ValueError(f'Invalid bed_down_mm for {name}')
            if abs(entity['state']['bed_down_mm']-value) > 2.:
                entity['state']['bed_down_mm'] = value
                changes[name] = value
    if not set(measured) <= {entity['id'] for entity in patched['entities']}:
        raise ValueError('Measured printer bed is missing from the current layout')
    return patched, changes


def require_moveit_revision(root, revision, printer=None, *, bed_revision=None):
    status = read_json(root/'.runtime/workcell-scene/moveit-status.json')
    objects = {f'ax4lab_{printer}_fixed', f'ax4lab_{printer}_bed_z'} if printer is not None else set()
    # The bridge records an applied revision before waiting for live scale/UTM
    # acknowledgement. The printer objects and RViz markers are already applied.
    applied = (status.get('state') == 'connected' or (printer is not None and status.get('state') == 'pending'
               and status.get('message') in ('Waiting for scale', 'Waiting for utm', 'Waiting for scale/utm')))
    bed_pending = bed_revision is not None and (
        status.get('bed_revision', 0) != bed_revision or status.get('source_bed_revision', 0) != bed_revision
    )
    if (status.get('revision') != revision or status.get('source_revision') != revision or bed_pending
            or not applied or not 0 <= time.time()-status.get('timestamp', 0) <= 3
            or not objects <= set(status.get('objects', ()))):
        raise RuntimeError(f'MoveIt has not yet acknowledged workcell revision {revision}')


def apply_bed_measurement(root, reading, *, check=None, ack_timeout=15.):
    """Apply a fresh reading to the same saved revision and confirm the scene handoff."""
    try:
        with urllib.request.urlopen(URL, timeout=3) as response:
            saved = json.load(response)
        patched, changes = bed_patch(saved['layout'], reading, time.time())
        revision, bed_revision = scene_revisions(saved['layout'])
        if changes:
            if check is not None:
                check()
            request = urllib.request.Request(URL, method='POST',
                data=json.dumps(dict(layout=patched, etag=saved['etag']), allow_nan=False).encode(),
                headers={'Content-Type': 'application/json'})
            with urllib.request.urlopen(request, timeout=45) as response:
                result = json.load(response)['layout']
            if (scene_revisions(result) != (revision, bed_revision + 1) or not all(
                    any(e['id'] == name and e.get('state', {}).get('bed_down_mm') == value for e in result['entities'])
                    for name, value in changes.items())):
                raise RuntimeError('AX4LAB did not confirm the requested bed update')
            bed_revision = result['bed_revision']
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f'AX4LAB rejected the bed update (HTTP {exc.code}): {exc.read(512).decode()}') from exc
    # Marker publication for RViz occurs immediately before the bridge records
    # the applied revision after MoveIt accepts the collision objects.
    deadline = time.monotonic()+ack_timeout
    while True:
        try:
            require_moveit_revision(root, revision, reading.get('surface'), bed_revision=bed_revision)
        except RuntimeError as exc:
            if time.monotonic() >= deadline:
                state = 'saved' if changes else 'reports'
                raise RuntimeError(f'AX4LAB {state} revision {revision}; {exc}') from exc
            time.sleep(.25)
        else:
            break
    message = (f'MoveIt applied layout {revision}, beds {bed_revision}. Updated bed_down_mm: {changes}' if changes
               else f'Confirmed bed heights already match workcell revision {revision} within 2 mm.')
    return dict(revision=revision, bed_revision=bed_revision, changed=changes, message=message)


def require_idle_search(root):
    folder = root/'.runtime/grasp-search'
    status = read_json(folder/'status.json')
    if (status.get('busy') is not False or status.get('cloud_attached')
            or not 0 <= time.time()-status.get('timestamp', 0) <= 3):
        raise RuntimeError('Bed refresh requires an idle search session')


def sync_bed_heights(root):
    require_idle_search(root)
    return apply_bed_measurement(root, read_json(root/'.runtime/grasp-search/tracking-surfaces.json'),
                                 check=lambda: require_idle_search(root))['message']
