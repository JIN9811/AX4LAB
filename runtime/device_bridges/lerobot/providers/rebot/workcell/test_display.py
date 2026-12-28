"""Regression checks for small features and hard surfaces in the Live viewer."""
import gzip
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from build_display import DISPLAY_VERSION, build_display, depth_guard_faces, shaded_part


class DisplayTests(unittest.TestCase):
    def test_crease_splits_shading_without_moving_corners(self):
        # Two coplanar facets with a duplicated STL seam, then a 90 degree fold.
        vertices = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 1, 0],
                             [1, 0, 0], [1, 1, 0], [0, 0, 0.0001]], dtype="<f4")
        faces = np.array([[0, 1, 2], [3, 4, 5], [1, 0, 6]])
        points, indices, normals = shaded_part(vertices, faces)
        np.testing.assert_array_equal(points[indices], vertices[faces])
        self.assertEqual(indices[0, 1], indices[1, 1])
        self.assertNotEqual(indices[0, 1], indices[2, 0])
        np.testing.assert_allclose(normals[indices[:2], 2], 1)
        np.testing.assert_allclose(normals[indices[2], 1], 1)

    def test_guard_is_limited_to_long_thin_faces_on_solid_parts(self):
        points = np.array([[0, 0, 0], [1, 0, 0], [0, .00004, 0], [0, .01, .02]])
        faces = np.array([[0, 1, 2], [1, 2, 3]])
        self.assertEqual(depth_guard_faces(points, faces), [0])
        self.assertFalse(depth_guard_faces(points * [1, 1, .001], faces))
        self.assertFalse(depth_guard_faces(points, faces[1:]))

    def test_cache_preserves_all_triangles_and_cad_normals(self):
        # A thin panel. The odd index count tests alignment of the next array.
        vertices = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [1, 1, 0],
                             [0, 1, 0.0001]], dtype="<f4")
        faces = np.array([[0, 1, 2], [2, 1, 3], [2, 3, 4]], dtype="<u4")
        normals = np.array([[0, 0, 1]]*4 + [[0, -1, 0]], dtype="<f4")
        part = {"name": "panel", "link": "bed_z"}
        raw = bytearray()
        for key, values in (("vertices", vertices), ("faces", faces), ("normals", normals)):
            part[key] = {"offset": len(raw), "count": values.size}
            raw.extend(values.tobytes())
        with tempfile.TemporaryDirectory() as folder:
            assets = Path(folder)
            manifest = assets / "manifest.json"
            manifest.write_text(json.dumps({"printer": {"bytes": len(raw)}}))
            (assets / "printer.json").write_text(json.dumps({"parts": [part]}))
            (assets / "printer.bin").write_bytes(raw)
            build_display(assets)
            record = json.loads(manifest.read_text())["printer"]
            self.assertEqual(record["display_version"], DISPLAY_VERSION)
            dest = assets / "display" / f"v{DISPLAY_VERSION}"
            meta = json.loads((dest / "printer.json").read_text())
            blob = (dest / "printer.bin.gz").read_bytes()
            self.assertEqual(record["display_bytes"], len(blob))
            packed = gzip.decompress(blob)
            self.assertEqual(len(packed), meta["raw_bytes"])
            result = meta["parts"][0]
            self.assertTrue(result["faces"]["uint16"])
            self.assertEqual(result["link"], "bed_z")
            for key, values in (("vertices", vertices), ("faces", faces), ("normals", normals)):
                row = result[key]
                self.assertEqual(row["offset"] % 4, 0)
                unpacked = np.frombuffer(packed, "<u2" if key == "faces" else "<f4",
                                         row["count"], row["offset"])
                np.testing.assert_array_equal(unpacked, values.ravel())
