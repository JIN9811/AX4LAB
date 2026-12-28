"""Pack the installed MoveIt visual links for the read-only Live card.

Run in the Virtual Lab workcell build environment. This only
writes the web asset. It never modifies source, planning or collision meshes.
"""
import gzip
import json
from pathlib import Path
import sys

import numpy as np
import trimesh

RUNTIME = Path(__file__).resolve().parents[3]
PROVIDER = RUNTIME / "device_bridges/lerobot/providers/rebot/runtime"
sys.path.insert(0, str(PROVIDER / "tools"))
sys.path.insert(0, str(PROVIDER.parent / "workcell"))
from build_display import depth_guard_faces, shaded_part
from export_workcell_preview import scene_data
from rebot_vr_mock import gripper_assets

VENDOR = PROVIDER / "src/rebot_vr_mock/vendor"
TARGET = RUNTIME / "web/static/b601-live.bin.gz"


def pack(source, scale, output):
    # Use the same crease boundaries and angle-weighted normals as Virtual Lab.
    # Keep STL coordinates in link-local space so the two arms share GPU buffers.
    mesh = trimesh.load_mesh(VENDOR / source, process=False)
    points, indices, normals = shaded_part(mesh.vertices.astype("<f4"), mesh.faces)
    if not np.array_equal(points[indices], mesh.vertices[mesh.faces].astype("<f4")):
        raise ValueError(f"Changed source facets in {source}")
    guards = depth_guard_faces(points * scale, indices)
    # Put thin fillets last, so only those triangles need explicit depth shading.
    if guards:
        indices = np.concatenate((np.delete(indices, guards, axis=0), indices[guards]))
    small = len(points) <= 65535
    entry = {"uint16": small, "guard_count": 3 * len(guards)}
    for key, values, dtype in (
        ("vertices", points, "<f4"),
        ("normals", np.rint(normals * 32767), "<i2"),
        ("faces", indices, "<u2" if small else "<u4"),
    ):
        output.extend(bytes(-len(output) % 4))
        entry[key] = [len(output), values.size]
        output.extend(np.asarray(values, dtype=dtype).tobytes())
    return entry


def build():
    scene = scene_data()
    parts, meshes, output = [], {}, bytearray()
    selection = gripper_assets.AssetConfig().read()["arms"]
    for side, kind in selection.items():
        for jaw in ("left", "right"):
            for part in gripper_assets.parts(kind, jaw):
                scene["objects"].append(dict(link=f"{side}_gripper_{jaw}", kind="mesh",
                                             url="robot/"+part["mesh"], color=part["color"]))
    for obj in scene["objects"]:
        if obj["link"] == "table_top":
            parts.append(obj)
        elif obj["kind"] == "mesh" and obj["link"].startswith(("left_", "right_")):
            source = obj.pop("url").removeprefix("robot/")
            if source not in meshes:
                meshes[source] = pack(source, obj.get("scale", [1, 1, 1]), output)
            parts.append(dict(obj, mesh=source))
    result = dict(robot=scene["robot"], parts=parts, meshes=meshes, grippers=selection)
    header = json.dumps(result, separators=(",", ":"), allow_nan=False).encode()
    header += b" " * (-len(header) % 4)
    data = len(header).to_bytes(4, "little") + header + output
    tmp = TARGET.with_suffix(".tmp")
    tmp.write_bytes(gzip.compress(data, compresslevel=5, mtime=0))
    tmp.replace(TARGET)
    print(len(meshes), "unique meshes,", sum(m["faces"][1]//3 for m in meshes.values()),
          "triangles,", len(output), "buffer bytes,", TARGET.stat().st_size, "compressed bytes")


if __name__ == "__main__":
    build()
