"""Host-side identity and readiness for dual RS CAN; no CAN frames are sent."""
from contextlib import ExitStack, contextmanager
import json
import math
import os
from pathlib import Path
import re
import socket
import subprocess
import tempfile

if __package__ and '.' in __package__:
    from ..src.rebot_vr_mock.rebot_vr_mock import side_identity as identity
    from ..src.rebot_vr_mock.rebot_vr_mock.motor_lifecycle import can_ownership
else:  # Standalone planning.py inserts its own runtime root.
    from src.rebot_vr_mock.rebot_vr_mock import side_identity as identity
    from src.rebot_vr_mock.rebot_vr_mock.motor_lifecycle import can_ownership

NET = Path('/sys/class/net')
ALLOWLIST = Path('/etc/ax4lab/rs-can.json')
SOCKET = '/run/ax4lab-rs-can.sock'
SETUP = ('Ask an administrator to provision this RS CAN pair with '
         'install/install_rebot_can.sh, then run ax4lab doctor --integration rebot_can')


class PrecheckRefused(RuntimeError):
    """A confirmed rejection before any profile write or activation send."""
    not_dispatched = True


def _discover():
    result = subprocess.run(['/usr/sbin/ip', '-json', '-details', 'link', 'show', 'type', 'can'],
                            capture_output=True, text=True, check=True, timeout=3)
    links = {row['ifname']: row for row in json.loads(result.stdout)}
    adapters = []
    for path in sorted(NET.iterdir()):
        if (path / 'type').read_text().strip() != '280':
            continue
        usb = (path / 'device').resolve().parent
        if not (usb / 'serial').is_file():
            continue
        name = path.name
        row = links.get(name)
        if (not row or row['ifindex'] != int((path / 'ifindex').read_text())
                or not all((usb / attr).is_file() for attr in ('idVendor', 'idProduct'))
                or row['linkinfo']['info_kind'] != 'can' or not isinstance(row['flags'], list)):
            raise ValueError(f'{name}: unsupported or changed USB CAN adapter')
        info = row['linkinfo']
        data = info['info_data']
        rate = data.get('bittiming', {}).get('bitrate', data.get('bittiming_bitrate'))
        adapters.append(dict(serial=(usb / 'serial').read_text().rstrip('\n'), interface=name,
                             up='UP' in row['flags'], bitrate=rate, state=data.get('state')))
    return adapters


def _links_ready(pair, adapters):
    ready = True
    for side, serial in pair.items():
        matches = [a for a in adapters if a['serial'] == serial]
        if len(matches) != 1:
            raise ValueError(f'{side}: expected one USB CAN adapter {serial}, found {len(matches)}')
        link = matches[0]
        if not re.fullmatch(r'can[0-9]+', link['interface']):
            raise ValueError(f'{side}: unsupported CAN interface')
        if link['up']:
            if link['bitrate'] != 1_000_000 or link['state'] != 'ERROR-ACTIVE':
                raise ValueError(f"{side}: expected ERROR-ACTIVE at 1 Mbit/s; "
                                 f"got {link['state']} at {link['bitrate']}")
        elif link['state'] != 'STOPPED':
            raise ValueError(f"{side}: unsafe CAN state {link['state']}")
        else:
            ready = False
    return ready


def _finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def _calibration(root, pair):
    width_path = root / 'config/gripper-width.json'
    if Path(os.getenv('REBOT_GRIPPER_WIDTH_CONFIG', width_path)).resolve() != width_path.resolve():
        raise ValueError('RS CAN requires identical host and container gripper calibration')
    zeros = identity.read_json(root / 'config/gripper-zero.json')
    if zeros.get('schema') != 'gripper_closed_reference_v1':
        raise ValueError('Invalid gripper calibration')
    widths = {}
    if width_path.exists():
        data = identity.read_json(width_path)
        if data.get('schema') != 'rebot.gripper-width.v1' or not isinstance(data.get('adapters'), dict):
            raise ValueError('Invalid gripper width profile')
        widths = data['adapters']
    for side, serial in pair.items():
        record = zeros['adapters'].get(serial, {})
        zero = record.get('closed_native_deg')
        span = record.get('open_travel_deg', 270)
        if (record.get('side', side) != side or not _finite(zero)
                or not _finite(span) or not 0 < span < 720):
            raise ValueError(f'{side}: incompatible or missing gripper calibration for {serial}')
        if serial in widths:
            width = widths[serial]
            if (width.get('side', side) != side or width.get('closed_native_deg') != zero
                    or not _finite(width.get('slope_m_per_rad')) or width['slope_m_per_rad'] <= 0
                    or not _finite(width.get('offset_m'))):
                raise ValueError(f'{side}: gripper width calibration mismatch for {serial}')
    return zeros['adapters']


def _check_retained(state, pair, zeros):
    # Legacy control-state files have no serials; their companion HOLD file does.
    hold = state / 'motor-hold-targets.json'
    control = state / 'motor-control-state.json'
    known_pair = identity.DEFAULT_SERIALS
    for path in (hold, control):
        if not path.exists():
            continue
        saved = identity.read_json(path)
        serials = saved.get('adapter_serials', known_pair if path == control else None)
        if saved.get('side_schema') != identity.SIDE_SCHEMA or serials != pair:
            raise ValueError(f'{path.name}: retained motor state belongs to another pair or arm schema')
        if path == hold:
            known_pair = pair
            for side, arm in saved['arms'].items():
                record = zeros[pair[side]]
                saved_gripper = arm.get('gripper')
                if saved_gripper is not None and (
                    saved_gripper.get('zero_native', 0.) != math.radians(record['closed_native_deg'])
                    # Older HOLD files predate travel metadata. Explicit spans
                    # must also match when the calibration reverts to 270°.
                    or (('open_travel_deg' in record or 'open_travel_rad' in saved_gripper)
                        and saved_gripper.get('open_travel_rad') != math.radians(record.get('open_travel_deg', 270)))
                ):
                    raise ValueError(f'{side}: retained HOLD uses a different gripper calibration')


def _check_owner(owner, pair, zeros):
    if owner.get('adapter_serials') != pair or owner.get('side_schema') != identity.SIDE_SCHEMA:
        raise ValueError('Planning owner does not match active RS CAN links')
    # Released and faulted arms may have no retained HOLD, but their readers
    # still use the coordinates captured when the owner started.
    readers = owner.get('gripper_coordinates')
    if not isinstance(readers, dict) or readers.keys() != pair.keys():
        raise ValueError('Planning owner missing gripper coordinates')
    for side, serial in pair.items():
        live = readers[side]
        record = zeros[serial]
        span = math.radians(record['open_travel_deg']) if 'open_travel_deg' in record else None
        if (not isinstance(live, dict) or not _finite(live.get('zero_native_rad'))
                or live['zero_native_rad'] != math.radians(record['closed_native_deg'])
                or 'open_travel_rad' not in live or live['open_travel_rad'] != span
                or (span is not None and not _finite(live['open_travel_rad']))):
            raise ValueError(f'{side}: planning owner uses a different gripper calibration')


def _request_up(pair):
    attempted = False
    try:
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(12)
            client.connect(SOCKET)
            attempted = True  # even a failed sendall may have sent data
            client.sendall(json.dumps(pair).encode() + b'\n')
            with client.makefile('rb') as stream:
                line = stream.readline(4096)
            if not line.endswith(b'\n'):
                raise RuntimeError('Incomplete RS CAN activation response')
            reply = json.loads(line)
            if not isinstance(reply, dict) or reply.get('ok') is not True:
                reason = reply.get('error') if isinstance(reply, dict) else None
                raise RuntimeError(reason or 'RS CAN activation failed')
    except OSError as exc:
        if not attempted:
            raise PrecheckRefused(f'{SETUP}: {exc}') from exc
        raise RuntimeError(f'RS CAN activation outcome unknown: {exc}') from exc


def status(root: Path, *, state: Path | None = None, owner: dict | None = None) -> dict:
    info = dict(pair={'left': '', 'right': ''}, adapters=[], ready=False, provisioned=False, error='')
    try:
        info['pair'] = pair = identity.load_pair(root)
        info['adapters'] = _discover()
        legacy = False
        try:
            info['provisioned'] = identity.read_json(ALLOWLIST) == pair
        except FileNotFoundError:
            legacy = pair == identity.DEFAULT_SERIALS and not ALLOWLIST.is_symlink()
        up = _links_ready(pair, info['adapters'])
        zeros = _calibration(root, pair)
        if state is not None:
            _check_retained(state, pair, zeros)
        if owner is not None:
            _check_owner(owner, pair, zeros)
        if not info['provisioned'] and not (up and legacy):
            raise RuntimeError(SETUP)
        info['ready'] = up
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError,
            KeyError, TypeError, AttributeError, OverflowError) as exc:
        info['error'] = str(exc)
    return info


@contextmanager
def _locked(state, *names):
    with ExitStack() as locks:
        try:
            for name in names:
                locks.enter_context(can_ownership(state / name))
        except (OSError, RuntimeError) as exc:
            raise PrecheckRefused(str(exc)) from exc
        try:
            yield
        except (OSError, subprocess.SubprocessError, TypeError, KeyError, AttributeError, OverflowError) as exc:
            raise RuntimeError(f'RS CAN verification failed: {exc}') from exc


def save_pair(root: Path, state: Path, pair: dict) -> dict:
    with _locked(state, 'planning-cli.lock', 'physical.lock', 'can-owner.lock'):
        try:
            pair = identity.validate_pair(pair)
            current = identity.load_pair(root)
            if any(s in current.values() and s != current[side] for side, s in pair.items()):
                raise ValueError('Cannot swap registered arms')
            _links_ready(pair, _discover())
            _check_retained(state, pair, _calibration(root, pair))
        except (ValueError, OSError, subprocess.SubprocessError, TypeError, KeyError, AttributeError, OverflowError) as exc:
            raise PrecheckRefused(str(exc)) from exc
        target = root / '.runtime/rs-can.json'
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile('w', dir=target.parent, delete=False) as out:
            temp = Path(out.name)
            try:
                json.dump(pair, out)
                out.flush()
                os.fsync(out.fileno())
                temp.replace(target)
            finally:
                temp.unlink(missing_ok=True)
        return status(root)


def planning_preflight(root: Path, state: Path, owner: dict | None = None) -> dict:
    """Caller holds planning-cli.lock. Reuse never attempts a link change."""
    if owner is not None:
        result = status(root, state=state, owner=owner)
        if not result['ready']:
            raise PrecheckRefused(result['error'] or 'Existing RS CAN links are not ready')
        return result
    with _locked(state, 'physical.lock', 'can-owner.lock'):
        result = status(root, state=state)
        if result['error']:
            raise PrecheckRefused(result['error'])
        pair = result['pair']
        if not result['ready']:
            _request_up(pair)
            result = status(root, state=state)
            if result['pair'] != pair or not result['ready']:
                raise RuntimeError(result['error'] or 'Both registered RS CAN links are not ready')
        return result


def ensure_up(root: Path, state: Path) -> dict:
    with _locked(state, 'planning-cli.lock'):
        return planning_preflight(root, state)
