"""Validated STL assets and the committed FoundationPose selection on a shared filesystem."""
from contextlib import contextmanager
import fcntl
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import struct
import tempfile

from .store import Conflict, atomic_json


MAX_STL_BYTES = 64 * 1024 * 1024
MAX_TRIANGLES = 1_000_000
_FACET = struct.Struct('<12fH')
_ID = re.compile(r'[0-9a-f]{64}')
_NUMBER = re.compile(rb'[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?')


def _ascii_facets(data):
    stream = io.BytesIO(data)

    def tokens():
        while True:
            line = stream.readline(4097)
            if not line:
                return []
            if len(line) > 4096 or not line.isascii() or b'\0' in line:
                raise ValueError('Invalid ASCII STL line.')
            fields = line.lower().split()
            if fields:
                return fields

    def vector(fields):
        if len(fields) != 3 or not all(_NUMBER.fullmatch(field) for field in fields):
            raise ValueError('Invalid ASCII STL coordinates.')
        return tuple(float(field) for field in fields)

    header = tokens()
    if not header:
        raise ValueError('Empty STL.')
    while header:
        if header[0] != b'solid':
            raise ValueError('Invalid STL solid header.')
        fields = tokens()
        while fields[:1] != [b'endsolid']:
            if fields[:2] != [b'facet', b'normal']:
                raise ValueError('Expected an STL facet normal.')
            normal = vector(fields[2:])
            if tokens() != [b'outer', b'loop']:
                raise ValueError('Expected an STL outer loop.')
            vertices = []
            for _ in range(3):
                fields = tokens()
                if fields[:1] != [b'vertex']:
                    raise ValueError('Expected three vertices per STL facet.')
                vertices.extend(vector(fields[1:]))
            if tokens() != [b'endloop'] or tokens() != [b'endfacet']:
                raise ValueError('Incomplete STL facet.')
            yield (*normal, *vertices)
            fields = tokens()
        header = tokens()


def _facets(data):
    if len(data) >= 84:
        count = struct.unpack_from('<I', data, 80)[0]
        if len(data) == 84 + count * _FACET.size:
            if count > MAX_TRIANGLES:
                raise ValueError('STL triangle count exceeds the limit.')
            for record in _FACET.iter_unpack(memoryview(data)[84:]):
                yield record[:12]
            return
    yield from _ascii_facets(data)


def _extend_bounds(bounds, a, b, c):
    lo, hi = bounds
    for i in range(3):
        lo[i] = min(lo[i], a[i], b[i], c[i])
        hi[i] = max(hi[i], a[i], b[i], c[i])


def _geometry(data, scale):
    surface = ([math.inf] * 3, [-math.inf] * 3)
    degenerate = ([math.inf] * 3, [-math.inf] * 3)
    count = 0
    for count, facet in enumerate(_facets(data), 1):
        if count > MAX_TRIANGLES:
            raise ValueError('STL triangle count exceeds the limit.')
        if not all(map(math.isfinite, facet)):
            raise ValueError('STL normals and vertices must be finite.')
        ax, ay, az, bx, by, bz, cx, cy, cz = (x * scale for x in facet[3:])
        ux, uy, uz = bx - ax, by - ay, bz - az
        vx, vy, vz = cx - ax, cy - ay, cz - az
        cross = (uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx)
        if not all(map(math.isfinite, cross)):
            raise ValueError('Invalid STL triangle dimensions.')
        bounds = surface if any(cross) else degenerate
        _extend_bounds(bounds, (ax, ay, az), (bx, by, bz), (cx, cy, cz))
    # CAD exports can include isolated zero-area facets. Require the real
    # surface to span all axes, and account for every stored vertex in the size.
    lo, hi = surface
    if not all(hi[i] - lo[i] > .001 for i in range(3)):
        raise ValueError('Scaled STL surface must span more than 1 mm on each axis.')
    dimensions = [max(hi[i], degenerate[1][i]) - min(lo[i], degenerate[0][i]) for i in range(3)]
    if not all(d < .15 for d in dimensions):
        raise ValueError('Scaled STL dimensions must be less than 150 mm on each axis.')
    return count, dimensions


def _validate_upload(name, data, scale):
    if (not isinstance(name, str) or not name.strip() or len(name) > 255
            or not name.isprintable() or '/' in name or '\\' in name or name.strip() in {'.', '..'}):
        raise ValueError('Invalid STL name.')
    if not isinstance(data, bytes) or not 0 < len(data) <= MAX_STL_BYTES:
        raise ValueError('STL files must contain 1 byte to 64 MiB.')
    if type(scale) not in (int, float) or not 0 < scale <= 1:
        raise ValueError('STL scale to metres must be greater than zero and at most one.')


def valid_stl_id(ident):
    if not isinstance(ident, str) or not _ID.fullmatch(ident):
        raise ValueError('Invalid STL ID.')
    return ident


def _entry(state, ident):
    valid_stl_id(ident)
    for item in state['items']:
        if item['id'] == ident:
            return item
    raise FileNotFoundError('Unknown STL model.')


def _sync_directory(directory):
    fd = os.open(directory, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class StlLibrary:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.index = self.directory / 'index.json'
        self.directory.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def _locked(self):
        # flock on a stable inode serializes both threads and separate processes,
        # including the console and physical runtime across a bind mount.
        with (self.directory / '.lock').open('ab') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def list(self):
        # The manifest is replaced atomically. Readers can see the last
        # committed selection even while the next model is being applied.
        try:
            return json.loads(self.index.read_bytes())
        except FileNotFoundError:
            return {'active_id': None, 'items': []}

    def mesh_path(self, ident):
        _entry(self.list(), ident)
        return self.directory / (ident + '.stl')

    def _insert(self, state, name, data, scale):
        _validate_upload(name, data, scale)
        scale = float(scale)
        digest = hashlib.sha256(data).digest()
        ident = hashlib.sha256(digest + struct.pack('>d', scale)).hexdigest()
        for item in state['items']:
            if item['id'] == ident:
                return item
        triangles, dimensions = _geometry(data, scale)
        item = {'id': ident, 'name': name.strip(), 'sha256': digest.hex(), 'scale_to_m': scale,
                'size_bytes': len(data), 'triangles': triangles, 'dimensions_m': dimensions}
        fd, temporary = tempfile.mkstemp(prefix='.mesh-', dir=self.directory)
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(data)
                stream.flush()
                os.fchmod(stream.fileno(), 0o444)
                os.fsync(stream.fileno())
            os.replace(temporary, self.directory / (ident + '.stl'))
            # Make the mesh directory entry durable before publishing a manifest
            # that references it, even if power is lost during the index update.
            _sync_directory(self.directory)
        finally:
            Path(temporary).unlink(missing_ok=True)
        state['items'].append(item)
        return item

    def add(self, name, data, scale_to_m):
        with self._locked():
            state = self.list()
            previous_count = len(state['items'])
            item = self._insert(state, name, data, scale_to_m)
            if len(state['items']) != previous_count:
                atomic_json(self.index, state)
            return item

    def seed(self, name, data, scale_to_m):
        with self._locked():
            state = self.list()
            if state['active_id'] is not None:
                return _entry(state, state['active_id'])
            item = self._insert(state, name, data, scale_to_m)
            state['active_id'] = item['id']
            atomic_json(self.index, state)
            return item

    @contextmanager
    def applying(self, ident):
        with self._locked():
            state = self.list()
            item = _entry(state, ident)
            yield {**item, 'dimensions_m': list(item['dimensions_m'])}
            if state['active_id'] != ident:
                state['active_id'] = ident
                atomic_json(self.index, state)

    def delete(self, ident):
        with self._locked():
            state = self.list()
            item = _entry(state, ident)
            if state['active_id'] == ident:
                raise Conflict('Select another STL model before deleting the active model.')
            state['items'].remove(item)
            # Remove the reference durably before unlinking its bytes.
            atomic_json(self.index, state)
            (self.directory / (ident + '.stl')).unlink(missing_ok=True)
            _sync_directory(self.directory)
