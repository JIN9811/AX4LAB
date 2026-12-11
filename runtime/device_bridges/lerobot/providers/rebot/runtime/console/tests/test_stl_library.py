import hashlib
import multiprocessing
import struct
import tempfile
import unittest
from pathlib import Path

from rebot_tasks import stl_library
from rebot_tasks.store import Conflict


O, X, Y, Z = (0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)
FACES = [(O, X, Y), (O, Z, X), (O, Y, Z), (X, Z, Y)]


def binary(faces=FACES):
    # A binary STL is allowed to start with the same word as ASCII STL.
    header = b'solid tetrahedron'.ljust(80, b' ')
    return header + struct.pack('<I', len(faces)) + b''.join(
        struct.pack('<12fH', 0, 0, 0, *a, *b, *c, 0) for a, b, c in faces)


def ascii_mesh(faces=FACES):
    lines = ['solid tetrahedron']
    for face in faces:
        lines.extend(['facet normal 0 0 0', 'outer loop'])
        lines.extend('vertex %s %s %s' % vertex for vertex in face)
        lines.extend(['endloop', 'endfacet'])
    lines.append('endsolid tetrahedron')
    return '\r\n'.join(lines).encode('ascii')


def try_delete(directory, ident, started, result):
    library = stl_library.StlLibrary(directory)
    started.set()
    try:
        library.delete(ident)
    except Conflict:
        result.put('active')
    else:
        result.put('deleted')


class StlLibraryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name) / 'library'
        self.library = stl_library.StlLibrary(self.directory)

    def test_binary_and_ascii_metadata_and_persistent_mesh(self):
        self.assertEqual(self.library.list(), {'items': [], 'active_id': None})
        entries = []
        for data, name in [(binary(), '시편 A.stl'), (ascii_mesh(), 'tetra.stl')]:
            entry = self.library.add(name, data, .025)
            self.assertRegex(entry['id'], r'^[a-f0-9]{64}$')
            self.assertEqual(entry, dict(id=entry['id'], name=name,
                sha256=hashlib.sha256(data).hexdigest(), size_bytes=len(data),
                triangles=4, scale_to_m=.025, dimensions_m=[.025, .025, .025]))
            self.assertEqual(self.library.mesh_path(entry['id']).read_bytes(), data)
            entries.append(entry)
        fresh = stl_library.StlLibrary(self.directory)
        self.assertEqual(fresh.list(), {'items': entries, 'active_id': None})

    def test_content_and_scale_deduplication_survives_deletion_of_other_scale(self):
        source = binary()
        first = self.library.add('small.stl', source, .02)
        duplicate = self.library.add('reupload.stl', source, .02)
        larger = self.library.add('large.stl', source, .04)
        self.assertEqual(first, duplicate)
        self.assertNotEqual(first['id'], larger['id'])
        old_path = self.library.mesh_path(first['id'])
        self.library.delete(first['id'])
        self.assertFalse(old_path.exists())
        self.assertEqual(self.library.mesh_path(larger['id']).read_bytes(), source)
        self.assertEqual(self.library.list()['items'], [larger])

    def test_bad_geometry_and_format_leave_no_registered_entries(self):
        data = binary()
        text = ascii_mesh()
        collinear = ((.01, .01, .01), (.02, .02, .02), (.03, .03, .03))
        for bad in (b'', data[:-1], data + b'X', binary([]), binary([collinear]),
                    binary([(O, X, Y), collinear]),  # zero-area faces must not inflate bounds
                    binary([((float('nan'), 1, 1), X, Y)]),
                    data[:84] + struct.pack('<f', float('inf')) + data[88:],
                    text.replace(b'outer loop', b'outer'), text.replace(b'endfacet', b''),
                    text.replace(b'endsolid', b''), text + b'\nextra', text.replace(b'0 0 0', b'0 inf 0'),
                    b'\x00' * (64 * 1024 * 1024 + 1)):
            with self.subTest(prefix=bad[:32], size=len(bad)), self.assertRaises(ValueError):
                self.library.add('bad.stl', bad, .025)
        self.assertEqual(self.library.list(), {'items': [], 'active_id': None})

    def test_scale_and_filenames_and_ids_are_checked(self):
        for scale in (.001, .15, 0, 1.1, True, '0.04', float('nan'), float('inf')):
            with self.subTest(scale=scale), self.assertRaises(ValueError):
                self.library.add('part.stl', binary(), scale)
        for name in ('../out.stl', '/tmp/out.stl', 'a\\part.stl', 'bad\nname', '', 'a' * 256):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.library.add(name, binary(), .02)
        for method in (self.library.mesh_path, self.library.delete):
            with self.assertRaises(ValueError):
                method('../out.stl')
            with self.assertRaises(FileNotFoundError):
                method('f' * 64)

    def test_seed_only_selects_initial_model_and_preserves_user_deletion(self):
        seed = self.library.seed('factory.stl', binary(), .025)
        self.assertEqual(self.library.list()['active_id'], seed['id'])
        self.assertEqual(self.library.seed('factory.stl', binary(), .025), seed)
        with self.assertRaises(Conflict):
            self.library.delete(seed['id'])
        target = self.library.add('new.stl', ascii_mesh(), .02)
        with self.library.applying(target['id']) as item:
            self.assertEqual(item, target)
        self.library.delete(seed['id'])
        fresh = stl_library.StlLibrary(self.directory)
        self.assertEqual(fresh.seed('factory.stl', binary(), .025), target)
        self.assertEqual(fresh.list(), {'active_id': target['id'], 'items': [target]})

    def test_rollback_keeps_previous_selection_and_success_blocks_concurrent_delete(self):
        initial = self.library.seed('initial.stl', binary(), .025)
        target = self.library.add('target.stl', ascii_mesh(), .025)
        with self.assertRaises(RuntimeError):
            with self.library.applying(target['id']):
                raise RuntimeError('worker load failed')
        self.assertEqual(self.library.list()['active_id'], initial['id'])
        ctx = multiprocessing.get_context('spawn')
        started, result = ctx.Event(), ctx.Queue()
        proc = ctx.Process(target=try_delete, args=(self.directory, target['id'], started, result))
        with self.library.applying(target['id']):
            proc.start()
            self.assertTrue(started.wait(5))
            proc.join(.1)
            self.assertTrue(proc.is_alive())
            self.assertEqual(self.library.list()['active_id'], initial['id'])
            self.assertTrue(self.library.mesh_path(target['id']).is_file())
        proc.join(5)
        self.assertEqual(proc.exitcode, 0)
        self.assertEqual(result.get(timeout=1), 'active')
        self.assertEqual(self.library.list()['active_id'], target['id'])

    def test_real_factory_upload_with_isolated_zero_area_facet(self):
        path = Path(__file__).resolve().parents[2] / 'assets/spinodoid/model.stl'
        entry = self.library.add('model.stl', path.read_bytes(), .0256)
        self.assertEqual(entry['triangles'], 71280)
        self.assertEqual(entry['sha256'], 'fe7a9105dc80ee461358dca72826f1e23b545e50e09ae67c410e8552ed394ea4')
        self.assertEqual(entry['dimensions_m'], [.0256] * 3)
