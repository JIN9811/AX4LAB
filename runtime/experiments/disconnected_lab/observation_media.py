"""Read a bounded, local RGB/depth clip and its presentation clock."""
from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path
import subprocess
from typing import Annotated, Literal

from pydantic import Field, FiniteFloat, model_validator
from experiments.disconnected_lab.contracts import Contract

MAX_FRAMES = 120
SHA = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Camera = Literal["left_camera_color_optical_frame", "right_camera_color_optical_frame"]
PROBE = ["/usr/bin/ffprobe", "-v", "error", "-protocol_whitelist", "pipe", "-f", "mov",
         "-enable_drefs", "0", "-use_absolute_path", "0", "-threads", "1", "-max_pixels", "2073600",
         "-max_alloc", "33554432", "-select_streams", "v:0", "-read_intervals", f"%+#{MAX_FRAMES + 1}",
         "-show_frames", "-show_entries", "frame=pts,width,height:stream=width,height,time_base,nb_frames,codec_name",
         "-of", "json", "pipe:0"]


class Track(Contract):
    camera_frame: Camera
    sha256: SHA


class Tracks(Contract):
    rgb: Track
    depth: Track


class Frame(Contract):
    time_ns: int = Field(strict=True, ge=0)
    world_from_optical: list[FiniteFloat] = Field(min_length=16, max_length=16)


class Intrinsics(Contract):
    fx: FiniteFloat = Field(gt=0)
    fy: FiniteFloat = Field(gt=0)
    cx: FiniteFloat
    cy: FiniteFloat


class Capture(Contract):
    schema_id: Literal["ax4lab.b601_observation_clip.v1"] = Field(alias="schema")
    producer: Literal["synthetic_fixture", "declared_cosmos_writer"]
    seed: int = Field(strict=True, ge=0)
    run_id: str
    specimen_id: str
    stage: str
    cycle: int = Field(strict=True, gt=0)
    route_digest: SHA
    receipt_sha256: SHA
    scene_sha256: SHA
    urdf_sha256: SHA
    clock: Literal["trajectory_elapsed_ns"]
    world_frame: Literal["world"]
    pose_convention: Literal["world_from_ros_optical_row_major_m"]
    camera_frame: Camera
    width: int = Field(ge=1, le=1920, strict=True)
    height: int = Field(ge=1, le=1080, strict=True)
    intrinsics_px: Intrinsics
    tracks: Tracks
    frames: list[Frame] = Field(min_length=1, max_length=MAX_FRAMES)

    @model_validator(mode="after")
    def synchronized(self):
        times = [f.time_ns for f in self.frames]
        if times != sorted(set(times)) or times[0] != 0:
            raise ValueError("Use increasing presentation times from the start of the recorded trajectory")
        if self.tracks.rgb.camera_frame != self.camera_frame or self.tracks.depth.camera_frame != self.camera_frame:
            raise ValueError("Both modalities must use the same optical render frame")
        if not (0 <= self.intrinsics_px.cx < self.width and 0 <= self.intrinsics_px.cy < self.height):
            raise ValueError("Principal point is outside the image")
        return self


def direct_file(path: Path, limit: int):
    if path.resolve() != path or not path.is_file() or not 0 < path.stat().st_size <= limit:
        raise ValueError("Missing, indirect or oversized capture artifact")
    return path


def generation(stat):
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def verify_track(folder, capture, kind):
    track = getattr(capture.tracks, kind)
    path = direct_file(folder / f"{kind}.mp4", 8 * 1024**2)
    with path.open("rb") as stream:
        opened = generation(os.fstat(stream.fileno()))
        if hashlib.file_digest(stream, "sha256").hexdigest() != track.sha256:
            raise ValueError(f"{kind} video checksum changed")
        stream.seek(0)
        # Only the open file is supplied. The demuxer cannot open media URLs or external data references.
        try:
            result = subprocess.run(PROBE, stdin=stream, capture_output=True, timeout=8)
        except FileNotFoundError as exc:
            raise ImportError("FFprobe is required to verify a capture") from exc
        if generation(os.fstat(stream.fileno())) != opened:
            raise ValueError("Capture video changed during inspection")
    if result.returncode or result.stderr:
        raise ValueError(f"{kind} video could not be decoded")
    metadata = json.loads(result.stdout)
    video, = metadata["streams"]
    frames = metadata["frames"]
    if (video.get("codec_name") != "h264" or video["width"] != capture.width or video["height"] != capture.height
            or int(video["nb_frames"]) != len(capture.frames) or len(frames) != len(capture.frames)):
        raise ValueError(f"{kind} dimensions, codec or frame count differs from the clip manifest")
    tick = Fraction(video["time_base"]) * 10**9
    for frame, expected in zip(frames, capture.frames, strict=True):
        if (round(int(frame["pts"]) * tick) != expected.time_ns or frame["width"] != capture.width
                or frame["height"] != capture.height):
            raise ValueError(f"{kind} decoded frame differs from the capture clock or dimensions")
    return {"file": path.name, "sha256": track.sha256, "frame_count": len(frames),
            "width": capture.width, "height": capture.height}, opened
