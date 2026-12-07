"""B601 evidence contracts exercised without MoveIt, OpenUSD or any device."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from experiments.disconnected_lab.contracts import digest


@pytest.mark.parametrize("foreign", [False, True])
def test_planning_model_pins_the_package_and_managed_gripper_geometry(tmp_path, monkeypatch, foreign):
    from experiments.disconnected_lab.b601_model import planning_model

    package = tmp_path / "package"
    source = package / "rebot_vr_mock/model.py"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"model source")
    (package / "mesh.stl").write_bytes(b"synthetic mesh")
    (package / "config").mkdir()
    (package / "config/workcell.json").write_bytes(b"{}")
    urdf = '<robot name="mock"><mesh filename="package://rebot_vr_mock/mesh.stl"/></robot>'

    def build_model(vendor, *, hardware, managed_grippers):
        assert vendor == package / "vendor"
        assert hardware == "mock" and managed_grippers is True
        return urdf, '<robot name="mock"/>'

    monkeypatch.setitem(sys.modules, "rebot_vr_mock", SimpleNamespace(
        model=SimpleNamespace(__file__=tmp_path / "elsewhere.py" if foreign else source, build_model=build_model),
        workcell=SimpleNamespace(data_root=lambda: package),
    ))
    if foreign:
        with pytest.raises(ValueError, match="selected package differ"):
            planning_model(package)
    else:
        robot, semantic, identity = planning_model(package)
        assert robot.attrib == semantic.attrib == {"name": "mock"}
        assert identity["mesh_hashes"] == {
            "package://rebot_vr_mock/mesh.stl": hashlib.sha256(b"synthetic mesh").hexdigest(),
        }
        assert identity["model_source_sha256"] == hashlib.sha256(b"model source").hexdigest()


def test_contact_envelope_requires_the_whole_convex_face():
    from experiments.disconnected_lab.platen_fit import face_envelope

    corners = np.array([[0., 0.], [1., 0.], [1., 1.], [0., 1.]])
    triangles = np.array([[corners[i], corners[(i + 1) % 4], [.5, .5]] for i in range(4)])
    envelope = face_envelope(triangles, 1)
    assert envelope.shape == (4, 3)
    assert np.max(envelope[:, :2] @ [.5, .5] + envelope[:, 2]) == pytest.approx(-.5)
    for corrupt in (triangles[:-1], np.concatenate([triangles, triangles[:1]]), triangles[:, ::-1]):
        with pytest.raises(ValueError):
            face_envelope(corrupt, 1)


@pytest.fixture
def capture_run(tmp_path):
    folder = tmp_path / "b601_capture"
    folder.mkdir()
    uid = "a" * 64
    row = {
        "run_id": "rehearsal", "specimen_id": "coupon", "cycle": 1,
        "data": {"urdf_sha256": uid, "model_source_sha256": "b" * 64, "mesh_hashes": {}},
    }
    (tmp_path / "transfer.json").write_text(json.dumps(row), encoding="utf-8")
    args = {"node": "transfer", "route_digest": "c" * 64, "receipt_sha256": digest(row),
            "scene": tmp_path / "scene.usdz", "scene_sha": "d" * 64, "grippers": tmp_path / "jaws.json"}
    for path in (args["scene"], args["grippers"]):
        path.write_bytes(b"fixture")
    trace = {"approved": True, "inflight": None, "digest": args["route_digest"], "stages": [{
        "id": "transfer", "action": "b601.transfer", "status": "Completed",
        "receipt": args["receipt_sha256"], "attempt": 1,
    }]}
    camera = "left_camera_color_optical_frame"
    pose = np.eye(4).flatten().tolist()
    manifest = {
        "schema": "ax4lab.b601_observation_clip.v1", "producer": "synthetic_fixture", "seed": 17,
        "run_id": "rehearsal", "specimen_id": "coupon", "cycle": 1, "stage": "transfer",
        "route_digest": args["route_digest"], "receipt_sha256": args["receipt_sha256"],
        "scene_sha256": args["scene_sha"], "urdf_sha256": uid,
        "clock": "trajectory_elapsed_ns", "world_frame": "world",
        "pose_convention": "world_from_ros_optical_row_major_m", "camera_frame": camera,
        "width": 16, "height": 16,
        "intrinsics_px": {"fx": 20., "fy": 20., "cx": 7.5, "cy": 7.5},
        "tracks": {kind: {"camera_frame": camera, "sha256": "e" * 64} for kind in ("rgb", "depth")},
        "frames": [{"time_ns": t, "world_from_optical": pose} for t in (0, 500_000_000, 1_000_000_000)],
    }
    return SimpleNamespace(root=tmp_path, folder=folder, trace=trace, args=args, manifest=manifest)


@pytest.mark.parametrize("fault", ["unapproved", "wrong_receipt", "foreign_clip", "desynchronized_clock"])
def test_capture_cannot_attach_to_wrong_or_unconfirmed_transfer(capture_run, fault):
    from experiments.disconnected_lab.observation_handoff import inspect_capture

    fixture = capture_run
    if fault == "unapproved":
        fixture.trace["approved"] = False
    elif fault == "wrong_receipt":
        fixture.trace["stages"][0]["receipt"] = "0" * 64
    elif fault == "foreign_clip":
        fixture.manifest["run_id"] = "different-run"
    else:
        fixture.manifest["frames"][2]["time_ns"] = 500_000_000
    (fixture.folder / "capture.json").write_text(json.dumps(fixture.manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="approved|matching completed|does not match|increasing"):
        inspect_capture(fixture.root, fixture.trace, **fixture.args)


def test_capture_verifies_real_media_and_binds_replayed_pose(capture_run, monkeypatch):
    from experiments.disconnected_lab.observation_handoff import inspect_capture

    if not (shutil.which("ffmpeg") and Path("/usr/bin/ffprobe").is_file()):
        pytest.skip("requires local FFmpeg and FFprobe")
    fixture = capture_run
    for kind, color in (("rgb", "blue"), ("depth", "gray")):
        media = fixture.folder / f"{kind}.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i",
                        f"color=c={color}:s=16x16:r=2", "-frames:v", "3", "-threads", "1",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(media)],
                       timeout=10, check=True)
        fixture.manifest["tracks"][kind]["sha256"] = hashlib.sha256(media.read_bytes()).hexdigest()
    manifest_path = fixture.folder / "capture.json"
    manifest_path.write_text(json.dumps(fixture.manifest), encoding="utf-8")

    def replay(scene, scene_sha, transfer, package, grippers, *, sample_times, optical_frame):
        assert sample_times == [0., .5, 1.]
        assert optical_frame == "left_camera_color_optical_frame"
        sample = {"world_from_optical": np.eye(4).flatten().tolist(), "positions_rad": [0.] * 6}
        return {
            "arms": {side: {"samples": [sample] * 3, "joint_names": [f"{side}_joint{i}" for i in range(1, 7)]}
                     for side in ("left", "right")},
            "urdf_sha256": transfer["urdf_sha256"], "srdf_sha256": "f" * 64,
            "workcell_sha256": "0" * 64, "default_prim": "/World", "optical_prim": "/World/Camera",
            "arm_articulations": {"left": "/World/Left", "right": "/World/Right"},
            "fixture": {"placement_calibrated": False},
        }

    # Only the external OpenUSD/MoveIt replay is substituted; the file, hash,
    # manifest and video checks above and below use real temporary artifacts.
    monkeypatch.setitem(sys.modules, "experiments.disconnected_lab.workcell_replay", SimpleNamespace(check_transfer=replay))
    receipt_before = (fixture.root / "transfer.json").read_bytes()
    result = inspect_capture(fixture.root, fixture.trace, **fixture.args)
    assert result["stage_receipt_sha256"] == fixture.args["receipt_sha256"]
    assert result["media"]["rgb"]["frame_count"] == 3
    assert result["frames"][-1]["time_ns"] == 1_000_000_000
    assert result["physics_stepped"] is result["collision_checked"] is False
    assert result["renderer_execution"] == "unverified" and result["cosmos_inference"] == "not_run"
    assert (fixture.root / "transfer.json").read_bytes() == receipt_before

    receipt_path = fixture.root / "transfer.json"
    read = Path.read_bytes

    def replace_after_read(path):
        value = read(path)
        if path == receipt_path:
            path.write_bytes(b'{"run_id":"different-run"}')
        return value

    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_bytes", replace_after_read)
        with pytest.raises(ValueError, match="Capture inputs changed"):
            inspect_capture(fixture.root, fixture.trace, **fixture.args)
    receipt_path.write_bytes(receipt_before)

    drift = deepcopy(fixture.manifest)
    drift["frames"][1]["world_from_optical"][3] = .02
    manifest_path.write_text(json.dumps(drift), encoding="utf-8")
    with pytest.raises(ValueError, match="camera pose differs"):
        inspect_capture(fixture.root, fixture.trace, **fixture.args)

    manifest_path.write_text(json.dumps(fixture.manifest), encoding="utf-8")
    (fixture.folder / "depth.mp4").write_bytes(b"tampered")
    with pytest.raises(ValueError, match="depth video checksum changed"):
        inspect_capture(fixture.root, fixture.trace, **fixture.args)
