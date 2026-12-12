"""Read existing captures or copy one Isaac frame. Never starts cameras/motion."""
import hashlib
import json
import math
from pathlib import Path
import sys as _path_sys
_path_sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from rebot_paths import resolve_paths
_rebot_paths = resolve_paths()

import socket
import time

from .config import CAMERAS, PROFILES, ROOT, TARGETS


def validate_request(request):
    if not isinstance(request, dict) or set(request) - {'target', 'source', 'question', 'context', 'model', 'reasoning'}:
        raise ValueError('Expected target, source, optional model, question and context.')
    if request.get('model', 'reason2') not in PROFILES:
        raise ValueError('model must be reason1 or reason2.')
    if type(request.get('reasoning', False)) is not bool:
        raise ValueError('reasoning must be a boolean.')
    if request.get('target') not in TARGETS:
        raise ValueError('Explicit target physical or isaac is required.')
    source = request.get('source')
    if not isinstance(source, dict) or source.get('kind') not in ('isaac_camera', 'capture'):
        raise ValueError('source.kind must be isaac_camera or capture.')
    if source.get('camera') not in CAMERAS:
        raise ValueError('Specify front, left_wrist or right_wrist camera.')
    allowed = {'kind', 'camera'} | ({'directory'} if source['kind'] == 'capture' else set())
    if set(source) != allowed:
        raise ValueError('Unexpected or missing source fields.')
    if source['kind'] == 'isaac_camera' and request['target'] != 'isaac':
        raise ValueError('An Isaac camera cannot be used as a physical observation.')
    if source['kind'] == 'capture':
        capture_directory(source['directory'])
    if not isinstance(request.get('question', ''), str) or len(request.get('question', '')) > 2000:
        raise ValueError('question must contain at most 2000 characters.')
    context = request.get('context', {})
    if (not isinstance(context, dict) or set(context) - {'task_id', 'run_id', 'stage_id'}
            or any(not isinstance(v, str) or len(v) > 128 for v in context.values())):
        raise ValueError('context accepts task_id, run_id, stage_id strings.')
    return request


def capture_directory(value):
    if not isinstance(value, str):
        raise ValueError('Capture directory must be a path.')
    path = Path(value).expanduser().resolve()
    roots = (ROOT / '.runtime', _rebot_paths.state_root)
    if not any(path.is_relative_to(root.resolve()) for root in roots):
        raise ValueError('Capture must be inside the runtime or rs-observer directory.')
    return path


def isaac_capture(camera, directory):
    # Only validated enum/path constants enter this local, read-only Kit request.
    # A unique directory avoids racing the shared /cameras/capture output files.
    code = (
        'import sys,time,json\nfrom pathlib import Path\nfrom PIL import Image\n'
        "m=sys.modules['__main__']\n"
        f"rgb,depth,meta=m.cameras.items[{camera!r}]['latest']\n"
        "assert m.runtime.timeline.is_playing(), 'Isaac timeline is stopped'\n"
        "assert 0 <= time.time()-meta['received_at'] < 3, 'Isaac camera frame is stale'\n"
        f"out=Path({str(directory)!r})\n"
        "Image.fromarray(rgb.copy()).save(out/'image.png')\n"
        "(out/'metadata.json').write_text(json.dumps(meta))\n"
        "print('AX4LAB_REASON_FRAME_OK')\n"
    )
    with socket.create_connection(('127.0.0.1', 8226), timeout=10) as connection:
        connection.sendall(code.encode())
        connection.shutdown(socket.SHUT_WR)
        chunks = []
        while block := connection.recv(65536):
            chunks.append(block)
            if sum(map(len, chunks)) > 1_000_000:
                raise RuntimeError('Unexpected Isaac capture response.')
    response = json.loads(b''.join(chunks))
    if response.get('status') != 'ok' or 'AX4LAB_REASON_FRAME_OK' not in response.get('output', ''):
        raise RuntimeError('Isaac capture failed: ' + str(response)[:600])
    return directory / 'image.png', directory / 'metadata.json'


def capture_files(directory, camera):
    if (directory / (camera + '.png')).is_file():
        return directory / (camera + '.png'), directory / (camera + '.json')
    return directory / 'color.png', directory / 'metadata.json'


def observe(request, directory):
    from PIL import Image
    source = request['source']
    directory.mkdir(parents=True, exist_ok=True)
    live = source['kind'] == 'isaac_camera'
    image_path, metadata_path = (isaac_capture(source['camera'], directory) if live else
                                capture_files(capture_directory(source['directory']), source['camera']))
    # Resolve individual files too, to prevent a capture directory symlink escape.
    if not live:
        capture_directory(str(image_path.resolve().parent))
        capture_directory(str(metadata_path.resolve().parent))
    metadata = json.loads(metadata_path.read_text())
    json.dumps(metadata, allow_nan=False)
    simulated = metadata.get('simulation', False)
    if not isinstance(simulated, bool) or simulated != (request['target'] == 'isaac'):
        raise ValueError('Capture simulation metadata does not match the requested target.')
    frame = metadata.get('frame_id', metadata.get('frame', ''))
    camera = source['camera']
    if camera.endswith('_wrist'):
        side = camera.split('_')[0]
        if metadata.get('side', side) != side or side not in frame:
            raise ValueError('Capture side/frame does not match the requested camera.')
    elif 'front' not in frame:
        raise ValueError('Capture frame does not identify the front camera.')
    stamp = metadata.get('received_at', metadata.get('time'))
    if not isinstance(stamp, (float, int)) or not math.isfinite(stamp) or stamp <= 0:
        raise ValueError('Capture timestamp is missing or invalid.')
    age = time.time() - stamp
    if age < -1 or (live and age >= 3):
        raise ValueError('Capture time is inconsistent or live image is stale.')
    with Image.open(image_path) as im:
        if im.width * im.height > 16_000_000:
            raise ValueError('Image exceeds 16 megapixels.')
        rgb = im.convert('RGB')
        rgb.thumbnail((1280, 1280))
        rgb.save(directory / 'input.png')
    evidence = {'target': request['target'], 'camera': camera,
                'mode': 'live_snapshot' if live else 'recorded_capture',
                'captured_at': stamp, 'age_at_request_s': round(age, 3),
                'frame_id': frame, 'metadata': metadata,
                'sha256': hashlib.sha256((directory / 'input.png').read_bytes()).hexdigest()}
    (directory / 'observation.json').write_text(json.dumps(evidence, indent=2))
    return directory / 'input.png', evidence
