"""Synchronized A/B-fit movie. The three fine traces are measured force, not video."""

import argparse
import csv
import subprocess
from pathlib import Path

import cv2
import numpy as np

from contracts import digest, save_json
from run_experiment import load

INK = (48, 34, 22)
PALE = (237, 233, 229)
TEAL = (131, 122, 0)
ORANGE = (45, 103, 205)
SLATE = (121, 107, 89)


def text(frame, s, x, y, color=INK, size=0.51, weight=1):
    cv2.putText(
        frame, s, (x, y), cv2.FONT_HERSHEY_SIMPLEX, size, color, weight, cv2.LINE_AA
    )


def draw(path):
    with (path / "curves.csv").open() as stream:
        rows = list(csv.DictReader(stream))
    grid = np.array([float(r["d_mm"]) for r in rows])
    labels = ["A_N", "B-fit_N", *[f"3Axis_{i}_N" for i in "123"]]
    y = np.array([[float(r[key]) / 1000 for r in rows] for key in labels])
    colors = [ORANGE, TEAL, SLATE, SLATE, SLATE]
    base = np.full((720, 1280, 3), 250, dtype="u1")
    cv2.rectangle(base, (0, 0), (1280, 70), INK, -1)
    text(base, "AX4LAB   /   GYROID  50", 34, 44, (255, 255, 255), 0.73, 2)
    text(base, "PLA     2 mm/min     36 mm stroke", 456, 44, PALE, 0.56)
    text(base, "A   /   NO UTM DATA", 35, 112, ORANGE, 0.60, 2)
    text(base, "B   /   FIT TO ALL THREE TESTS", 654, 112, TEAL, 0.60, 2)
    text(
        base,
        "Cosmos Predict 2.5    /    reduced-model video conditioning    /    no measured video",
        36,
        491,
        SLATE,
        0.49,
    )
    text(base, "FORCE   /   kN", 36, 535, INK, 0.49, 2)
    text(base, "Measured  3Axis  1 - 3", 37, 660, SLATE, 0.5)
    x = lambda d: round(311 + d / 36 * 900)
    vertical = lambda f: round(651 - f * 11.2)
    for d in range(0, 37, 6):
        cv2.line(base, (x(d), vertical(12)), (x(d), 651), PALE, 1)
        text(base, str(d), x(d) - 7, 678, SLATE, 0.46)
    for f in range(0, 13, 3):
        cv2.line(base, (311, vertical(f)), (1211, vertical(f)), PALE, 1)
        text(base, str(f), 276, vertical(f) + 4, SLATE, 0.45)
    text(base, "Crosshead travel (mm)", 667, 706, INK, 0.46)
    streams = [cv2.VideoCapture(str(path / k / "predict.mp4")) for k in ("A", "B-fit")]
    proc = subprocess.Popen(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "bgr24",
            "-s",
            "1280x720",
            "-r",
            "16",
            "-i",
            "-",
            "-c:v",
            "libx264",
            "-crf",
            "16",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(path / "comparison.mp4"),
        ],
        stdin=subprocess.PIPE,
    )
    try:
        for d in np.linspace(0.0, 36.0, 185):
            frame = base.copy()
            for stream, col in zip(streams, (35, 654)):
                ok, image = stream.read()
                if not ok:
                    raise ValueError("Short Predict clip")
                frame[128:468, col : col + 590] = cv2.resize(
                    image, (590, 340), interpolation=cv2.INTER_CUBIC
                )
            text(
                frame,
                f"{d:05.2f} mm     {d * 30:04.0f} s",
                967,
                44,
                (255, 255, 255),
                0.62,
                2,
            )
            cv2.line(
                frame,
                (x(d), vertical(12)),
                (x(d), 651),
                (189, 172, 150),
                1,
                cv2.LINE_AA,
            )
            for j in (2, 3, 4, 0, 1):
                curve = y[j]
                f = np.interp(d, grid, curve)
                if not np.isfinite(f):
                    continue
                pts = [
                    (x(u), vertical(v))
                    for u, v in zip(grid, curve)
                    if u <= d and np.isfinite(v)
                ]
                pts.append((x(d), vertical(f)))
                cv2.polylines(
                    frame,
                    [np.asarray(pts, np.int32)],
                    False,
                    colors[j],
                    2 if j < 2 else 1,
                    cv2.LINE_AA,
                )
                cv2.circle(
                    frame, pts[-1], 4 if j < 2 else 2, colors[j], -1, cv2.LINE_AA
                )
                if j < 2:
                    text(
                        frame,
                        f"{'AB'[j]}     {f:5.2f}",
                        36,
                        575 + j * 40,
                        colors[j],
                        0.74,
                        2,
                    )
            proc.stdin.write(frame.tobytes())
    finally:
        for stream in streams:
            stream.release()
        proc.stdin.close()
        if proc.wait():
            raise RuntimeError("Encoding failed")
    manifest = load(path / "ax4lab.json")
    manifest["comparison_video_sha256"] = digest(path / "comparison.mp4")
    if "comparison.mp4" not in manifest["artifacts"]:
        manifest["artifacts"].append("comparison.mp4")
    save_json(path / "ax4lab.json", manifest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("path", type=Path)
    draw(parser.parse_args().path)
