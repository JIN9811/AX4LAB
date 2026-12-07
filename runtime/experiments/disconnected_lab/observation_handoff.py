"""Join a synchronized observation clip to the approved, recorded B601 transfer."""
import hashlib
import json

import numpy as np

from experiments.disconnected_lab.adapters import PACKAGE
from experiments.disconnected_lab.contracts import digest
from experiments.disconnected_lab.observation_media import Capture, direct_file, generation, verify_track


def inspect_capture(root, trace, *, node, route_digest, receipt_sha256, scene, scene_sha, grippers):
    if not trace or not trace["approved"] or trace["inflight"] or trace["digest"] != route_digest:
        raise ValueError("Select the current approved rehearsal with confirmed outcomes")
    stage = next((entry for entry in trace["stages"]
                  if entry["id"] == node and entry["action"] == "b601.transfer"), None)
    if not stage or stage["status"] != "Completed" or not stage["receipt"] or stage["receipt"] != receipt_sha256:
        raise ValueError("The selected B601 transfer has no matching completed receipt")

    receipt = direct_file(root / f"{node}.json", 1024**2)
    receipt_generation = generation(receipt.stat())
    row = json.loads(receipt.read_bytes())
    if digest(row) != receipt_sha256:
        raise ValueError("The B601 stage receipt changed")
    transfer = row["data"]
    folder = root / "b601_capture"
    manifest = folder / "capture.json"
    if manifest.resolve() == manifest and not manifest.exists():
        raise FileNotFoundError("No observation clip has been attached to this transfer")
    direct_file(manifest, 192 * 1024)
    sources = {path: generation(path.stat()) for path in (manifest, scene, grippers)}
    sources[receipt] = receipt_generation
    raw = manifest.read_bytes()
    capture = Capture.model_validate_json(raw)
    if (capture.run_id != row["run_id"] or capture.specimen_id != row["specimen_id"]
            or capture.cycle != row["cycle"] or capture.stage != node
            or capture.route_digest != route_digest or capture.receipt_sha256 != receipt_sha256
            or capture.scene_sha256 != scene_sha or capture.urdf_sha256 != transfer["urdf_sha256"]):
        raise ValueError("Clip does not match the run, stage, scene or canonical robot")

    media = {}
    for kind in ("rgb", "depth"):
        track, stamp = verify_track(folder, capture, kind)
        media[kind] = track
        sources[folder / track["file"]] = stamp

    from experiments.disconnected_lab.workcell_replay import check_transfer

    times = [frame.time_ns / 1e9 for frame in capture.frames]
    replay = check_transfer(scene, scene_sha, transfer, PACKAGE, grippers,
                            sample_times=times, optical_frame=capture.camera_frame)
    arms = replay["arms"]
    side = capture.camera_frame.split("_", 1)[0]
    frames = []
    for index, frame in enumerate(capture.frames):
        matrix = arms[side]["samples"][index]["world_from_optical"]
        if not np.allclose(matrix, frame.world_from_optical, rtol=0, atol=1e-6):
            raise ValueError("Declared camera pose differs from the synchronized MoveIt-derived scene frame")
        frames.append({
            "time_ns": frame.time_ns,
            "world_from_optical": matrix,
            "arm_positions_rad": {side: arm["samples"][index]["positions_rad"] for side, arm in arms.items()},
        })

    if any(generation(path.stat()) != stamp for path, stamp in sources.items()):
        raise ValueError("Capture inputs changed during inspection")
    if any(path.resolve() != path for path in (manifest, receipt, *(folder / track["file"] for track in media.values()))):
        raise ValueError("Capture artifact location changed during inspection")

    return {
        "run_id": row["run_id"],
        "specimen_id": row["specimen_id"],
        "cycle": row["cycle"],
        "stage": node,
        "attempt": stage["attempt"],
        "route_digest": route_digest,
        "stage_receipt_sha256": receipt_sha256,
        "capture_sha256": hashlib.sha256(raw).hexdigest(),
        "scene": {
            "asset": scene.name,
            "sha256": scene_sha,
            "consumers": ["isaac_sim", "isaac_lab"],
            "urdf_sha256": replay["urdf_sha256"],
            "srdf_sha256": replay["srdf_sha256"],
            "model_source_sha256": transfer["model_source_sha256"],
            "mesh_manifest_sha256": digest(transfer["mesh_hashes"]),
            "workcell_sha256": replay["workcell_sha256"],
            "default_prim": replay["default_prim"],
            "arm_articulations": replay["arm_articulations"],
            "meters_per_unit": 1,
            "up_axis": "Z",
            "fixture": replay["fixture"],
        },
        "producer": capture.producer,
        "seed": capture.seed,
        "renderer_execution": "unverified",
        "physics_stepped": False,
        "collision_checked": False,
        "cosmos_inference": "not_run",
        "camera": {
            "frame": capture.camera_frame,
            "prim": replay["optical_prim"],
            "axes": "x-right y-down z-forward",
            "intrinsics_px": capture.intrinsics_px.model_dump(),
            "intrinsics_source": "declared",
            "pose_convention": capture.pose_convention,
        },
        "joint_names": {side: arm["joint_names"] for side, arm in arms.items()},
        "clock": capture.clock,
        "frames": frames,
        "media": media,
        "depth_representation": "visual_control_video",
        "cosmos_inputs": {
            "input_video_path": media["rgb"]["file"],
            "depth": {"input_control": media["depth"]["file"]},
        },
    }
