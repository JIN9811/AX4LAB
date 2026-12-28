"""Pack full-resolution visual meshes for the read-only workcell viewer."""

import gzip
import json
import logging
from pathlib import Path

import numpy as np

DISPLAY_VERSION = 3


def _unit(vectors):
    length = np.linalg.norm(vectors, axis=-1, keepdims=True)
    return vectors / np.where(length > 0, length, 1)


def shaded_part(vertices, faces):
    """Share normals across smooth edges only. Never collapse a triangle."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    # STL facets can have separate vertices at identical positions. Match
    # edges by exact coordinates, including where a round surface meets a cap.
    positions, ids = np.unique(vertices, axis=0, return_inverse=True)
    tris = ids.reshape(-1)[faces]
    corners = positions[tris].astype(np.float64)
    edges = np.roll(corners, -1, axis=1) - corners
    normal = _unit(np.cross(edges[:, 0], edges[:, 1]))
    start = tris.ravel()
    end = np.roll(tris, -1, axis=1).ravel()
    keys = np.minimum(start, end) * len(positions) + np.maximum(start, end)
    order = keys.argsort()
    groups, counts = np.unique(keys[order], return_index=True, return_counts=True)[1:]
    pairs = groups[counts == 2]
    a, b = order[pairs], order[pairs + 1]
    # Boundaries, non-manifold joints and creases have separate shading.
    cosine = np.sum(normal[a // 3] * normal[b // 3], axis=1)
    smooth = (start[a] == end[b]) & (end[a] == start[b]) & (cosine > np.cos(np.radians(30)))
    a, b = a[smooth], b[smooth]
    following = np.roll(np.arange(tris.size).reshape(-1, 3), -1, axis=1).ravel()
    rows, cols = np.r_[a, b], np.r_[following[b], following[a]]
    graph = coo_matrix((np.ones(len(rows), dtype=bool), (rows, cols)), shape=(tris.size, tris.size))
    count, index = connected_components(graph, directed=False)
    # Corner-angle weights avoid streaks on long, thin triangles.
    incoming = -np.roll(edges, 1, axis=1)
    angles = np.arctan2(np.linalg.norm(np.cross(edges, incoming), axis=2),
                        np.sum(edges * incoming, axis=2))
    weighted = angles[:, :, None] * normal[:, None, :]
    normals = np.zeros((count, 3))
    np.add.at(normals, index, weighted.reshape(-1, 3))
    points = np.empty((count, 3), dtype=vertices.dtype)
    points[index] = positions[start]
    normals = _unit(normals)
    # Zero-area facets have no normal. Keep their indices and avoid NaNs.
    normals[~np.any(normals, axis=1)] = [0, 0, 1]
    return points, index.reshape(-1, 3), normals


def visual_arrays(raw, part):
    def array(key, dtype):
        item = part[key]
        return np.frombuffer(raw, dtype, item["count"], item["offset"]).reshape(-1, 3)

    vertices, faces = array("vertices", "<f4"), array("faces", "<u4")
    if "normals" in part:
        return vertices, faces, array("normals", "<f4")
    return shaded_part(vertices, faces)


def depth_guard_faces(vertices, faces):
    """Mark long subpixel fillets that cause multisample depth leaks."""
    # Leave decals and thin inlays on the standard depth path, where
    # the gap to their backing surface can be only a few micrometres.
    if np.ptp(vertices, axis=0).min() < 0.0012:
        return []
    a, b, c = vertices[faces].transpose(1, 0, 2)
    ab, bc, ca = b - a, c - b, a - c
    longest_sq = np.maximum.reduce([np.sum(edge * edge, axis=1) for edge in (ab, bc, ca)])
    twice_area = np.linalg.norm(np.cross(ab, ca), axis=1)
    # Aspect ratio = longest edge / shortest altitude. Units are metres.
    return np.flatnonzero((longest_sq > 0.04 ** 2) & (longest_sq > 1500 * twice_area)).tolist()


def build(assets, name):
    meta = json.loads((assets / f"{name}.json").read_text())
    raw = (assets / f"{name}.bin").read_bytes()
    output, parts = bytearray(), []
    for part in meta["parts"]:
        vertices, faces, normals = visual_arrays(raw, part)
        # 65535 is the primitive restart index in WebGL 2.
        small = len(vertices) <= 65535
        record = dict(part)
        guarded = depth_guard_faces(vertices, faces)
        if guarded:
            record["depth_guard"] = guarded
        for key, dtype, data in (("vertices", "<f4", vertices), ("faces", "<u2" if small else "<u4", faces),
                                 ("normals", "<f4", normals)):
            output.extend(bytes(-len(output) % 4))
            record[key] = {"offset": len(output), "count": data.size}
            output.extend(np.asarray(data, dtype=dtype).tobytes())
        if small:
            record["faces"]["uint16"] = True
        parts.append(record)
    path = assets / "display" / f"v{DISPLAY_VERSION}" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    packed = gzip.compress(output, compresslevel=3, mtime=0)
    path.with_suffix(".bin.gz").write_bytes(packed)
    path.with_suffix(".json").write_text(json.dumps(
        {"parts": parts, "collisions": [], "bounds": meta.get("bounds"), "raw_bytes": len(output)},
        separators=(",", ":"),
    ))
    return len(packed)


def refresh_display(assets, names=()):
    """Display cache failures should never invalidate a finished source build."""
    try:
        return build_display(assets, names)
    except Exception:
        logging.getLogger(__name__).warning("Using full workcell assets for preview", exc_info=True)
        return False


def build_display(assets, names=()):
    manifest = assets / "manifest.json"
    records = json.loads(manifest.read_text())
    for name in names or records:
        records[name]["display_bytes"] = build(assets, name)
        records[name]["display_version"] = DISPLAY_VERSION
    manifest.write_text(json.dumps(records, indent=2))
    return True


if __name__ == "__main__":
    build_display(Path(__file__).resolve().parent / "assets")
