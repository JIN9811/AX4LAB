"""Prepare a support-free X2D first layer with the AX4LAB lower-bed finish.

Run from runtime with python -m scripts.prepare_x2d_first_layer_lower_bed SOURCE.
The output is a path trial. This module does not select a device, publish a job,
change a printer default or qualify a full specimen for compression.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import tempfile
import zipfile
from pathlib import Path
from uuid import uuid4
from xml.etree import ElementTree

from device_bridges.printer_fleet.providers.bambu_autoejection import (
    PARK_MARKER,
    PARK_MOVE,
    SCHEMA_MARKER,
    BambuGcodeAutoejectionPatcher,
    BambuGcodeAutoejectionValidator,
    extract_object_bounds_mm,
)
from scripts.prepare_x2d_first_layer_path_trial import first_layer_only

PLATE = "Metadata/plate_1.gcode"
SLICE = "Metadata/slice_info.config"
PROJECT = "Metadata/project_settings.config"
END = "; close powerlost recovery\n"


def _checked_plate(z):
    names = z.namelist()
    if len(set(names)) != len(names) or [n for n in names if n.lower().endswith(".gcode")] != [
        PLATE
    ]:
        raise ValueError("Expected one unambiguous X2D plate")
    if not {SLICE, PROJECT, PLATE + ".md5"}.issubset(names):
        raise ValueError("Missing Bambu project metadata")
    raw = z.read(PLATE)
    if hashlib.md5(raw).hexdigest() != z.read(PLATE + ".md5").decode().strip().lower():
        raise ValueError("Plate checksum mismatch")
    return raw.decode("utf-8")


def _shorten(z, output):
    full = _checked_plate(z)
    profile = json.loads(z.read(PROJECT))
    if (
        profile.get("printer_model") != "Bambu Lab X2D"
        or str(profile.get("enable_support")) != "0"
        or profile.get("brim_type") != "no_brim"
        or re.search(r"^; FEATURE: (?:Support|Brim)", full, re.MULTILINE | re.IGNORECASE)
        or SCHEMA_MARKER in full
        or PARK_MARKER in full
    ):
        raise ValueError("Expected an unpatched X2D project without supports or brim")
    layers = len(re.findall(r"^; CHANGE_LAYER$", full, re.MULTILINE))
    if layers < 2 or re.findall(r"^; total layer number: (.*)$", full, re.MULTILINE) != [
        str(layers)
    ]:
        raise ValueError("Layer count and toolpath do not agree")
    xml = z.read(SLICE)
    try:
        tree = ElementTree.fromstring(xml)
    except ElementTree.ParseError as exc:
        raise ValueError("Unreadable slice metadata") from exc
    plates = tree.findall("plate")
    ranges = tree.findall(".//layer_filament_list")
    expected = f'layer_ranges="0 {layers - 1}"'.encode()
    if (
        len(plates) != 1
        or [m.get("value") for m in plates[0].findall("metadata") if m.get("key") == "support_used"]
        != ["false"]
        or any(f.get("used_for_support") != "false" for f in plates[0].findall("filament"))
        or len(ranges) != 1
        or ranges[0].get("layer_ranges") != f"0 {layers - 1}"
        or xml.count(expected) != 1
    ):
        raise ValueError("Unsupported plate, material range or support metadata")
    text = first_layer_only(full)
    if (
        full.count(END) != 1
        or text.count("; CHANGE_LAYER\n") != 1
        or re.findall(r"^M73 L(\d+)\b", text, re.MULTILINE) != ["1"]
        or re.findall(r"^M991 S0 P(\d+)\b", text, re.MULTILINE) != ["0"]
        or re.search(r"^\s*G[0123]\s+[^;\n]*\bE[-+.\d]", text.split(END)[-1], re.MULTILINE)
    ):
        raise ValueError("Unexpected first-layer markers or extrusion during shutdown")
    heights = re.findall(r"^; Z_HEIGHT: ([\d.]+)$", text, re.MULTILINE)
    bounds = extract_object_bounds_mm(text)
    if not (
        len(heights) == 1
        and bounds["source"] == "extrusion_moves"
        and 0 < float(heights[0]) == bounds["min_z"] == bounds["max_z"]
    ):
        raise ValueError("Extrusion must be confined to the first layer")
    raw = text.encode()
    changes = {
        PLATE: raw,
        PLATE + ".md5": hashlib.md5(raw).hexdigest().encode(),
        SLICE: xml.replace(expected, b'layer_ranges="0 0"'),
    }
    with zipfile.ZipFile(output, "x", compression=zipfile.ZIP_DEFLATED) as out:
        for entry in z.infolist():
            name = entry.filename
            out.writestr(entry, changes[name] if name in changes else z.read(entry))
    return text.split(END)[0], bounds["max_z"], layers


def prepare(source: str | Path, root: str | Path) -> dict:
    """Return a validated artifact and receipt without creating any print request."""
    source = Path(source).resolve(strict=True)
    if not source.name.lower().endswith(".gcode.3mf"):
        raise ValueError("Choose a sliced Bambu project")
    base = Path(root).resolve() / "artifacts/bambu_cleanup_trials"
    base.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=base) as tmp:
        work = Path(tmp)
        trimmed = work / "first-layer.gcode.3mf"
        with source.open("rb") as f:
            digest = hashlib.file_digest(f, "sha256").hexdigest()
            with zipfile.ZipFile(f) as z:
                prefix, height, layers = _shorten(z, trimmed)
            f.seek(0)
            if hashlib.file_digest(f, "sha256").hexdigest() != digest:
                raise ValueError("Source changed during preparation")
        patcher = BambuGcodeAutoejectionPatcher(output_dir=work, post_print_action="lower_bed")
        result = patcher.patch_artifact(trimmed, plate_id=1)
        if not result.get("ok"):
            raise ValueError(result.get("blockers") or "Lower-bed validation failed")
        artifact = Path(result["patched_artifact_path"])
        with zipfile.ZipFile(artifact) as z:
            final = _checked_plate(z)
            if (
                final.count(END) != 1
                or final.split(END)[0] != prefix
                or final.count(PARK_MARKER) != 1
                or final.splitlines().count(PARK_MOVE) != 1
                or SCHEMA_MARKER in final
                or b'layer_ranges="0 0"' not in z.read(SLICE)
                or not BambuGcodeAutoejectionValidator().validate(
                    final, post_print_action="lower_bed"
                )["ok"]
            ):
                raise ValueError("First layer or lower-bed finish changed")
        with artifact.open("rb") as f:
            sha = hashlib.file_digest(f, "sha256").hexdigest()
        if sha != result["patched_sha256"]:
            raise ValueError("Patched project checksum mismatch")
        folder = base / ("x2d-first-layer-" + uuid4().hex[:12])
        path = folder / (folder.name + ".lower-bed.gcode.3mf")
        ready = work / "verified"
        ready.mkdir(mode=0o700)
        report = {
            "ok": True,
            "schema": "x2d.first_layer_path_rehearsal.v1",
            "trial_id": folder.name,
            "source": str(source),
            "source_sha256": digest,
            "artifact": str(path),
            "sha256": sha,
            "gcode_sha256": hashlib.sha256(final.encode()).hexdigest(),
            "source_layers": layers,
            "actual_print_height_mm": height,
            "printed_layers": 1,
            "enable_support": False,
            "post_print_action": "lower_bed",
            "park_z_mm": 256,
            "manual_removal_required": True,
            "will_publish": False,
            "estimates_scope": "full_source",
        }
        (ready / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        artifact.replace(ready / path.name)
        ready.rename(folder)
        return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    args = parser.parse_args()
    print(json.dumps(prepare(args.source, Path(__file__).resolve().parents[2]), indent=2))
