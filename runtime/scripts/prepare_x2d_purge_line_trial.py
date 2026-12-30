"""Build a purge-only X2D trial from a Bambu Studio slice. No printer I/O."""
from hashlib import md5, sha256
from pathlib import Path
import json
import re
from uuid import uuid4
import zipfile

from device_bridges.printer_fleet.providers.bambu_autoejection import (
    PARK_BED_C, PARK_MOVE, PURGE_TRIAL, BambuGcodeAutoejectionPatcher, purge_start_options, purge_trial_lift,
)
from scripts.prepare_x2d_first_layer_lower_bed import END, PLATE, PROJECT, SLICE, _checked_plate


def prepare(source, root):
    source = Path(source).resolve(strict=True)
    raw = source.with_name("plate_1.gcode").read_text()
    start = "; MACHINE_START_GCODE_END\n"
    prefix, sep, _ = raw.partition(start)
    _, close, suffix = raw.rpartition(END)
    if not sep or not close or raw.count(start) != 1 or raw.count(END) != 1:
        raise ValueError("Missing native machine boundaries")
    text = prefix + sep + PURGE_TRIAL + "\n" + close + suffix
    body, _, _ = text.partition("\n;======== X2D end gcode ==========\n")
    if purge_trial_lift(body.splitlines()) is None or "; CHANGE_LAYER\n" in text:
        raise ValueError("Expected the native X2D nozzle load line without a model")
    text = re.sub(r"^; total layer number: .*", "; total layer number: 0", text, flags=re.M)
    text = re.sub(r"^; max_z_height: .*", "; max_z_height: 0.60", text, flags=re.M)
    trial = "x2d-purge-" + uuid4().hex[:10]
    folder = Path(root).resolve() / "artifacts" / "bambu_cleanup_trials" / trial
    folder.mkdir(parents=True)
    path = folder / (trial + ".gcode.3mf")
    with zipfile.ZipFile(source) as z:
        original = _checked_plate(z)
        if (json.loads(z.read(PROJECT))["printer_model"] != "Bambu Lab X2D"
                or not original.endswith(close + suffix)
                or not original.partition("\n;===== nozzle load line")[0].partition(
                    "\n; AX4LAB G130 line removed")[0].endswith(prefix.partition("\n;===== nozzle load line")[0])):
            raise ValueError("Plate and unfiltered Bambu Studio output differ")
        changes = {PLATE: text.encode(), PLATE+".md5": md5(text.encode()).hexdigest().encode(),
                   SLICE: re.sub(rb'layer_ranges="0 \d+"', b'layer_ranges="0 0"', z.read(SLICE))}
        with zipfile.ZipFile(path, "x") as out:
            for info in z.infolist():
                out.writestr(info, changes.get(info.filename, z.read(info.filename)))
    patcher = BambuGcodeAutoejectionPatcher(output_dir=folder, post_print_action="lower_bed")
    result = patcher.patch_artifact(path)
    if not result.get("ok"):
        raise ValueError(result.get("blockers") or result.get("failure_code"))
    artifact = Path(result["patched_artifact_path"])
    with zipfile.ZipFile(artifact) as z:
        final = _checked_plate(z)
        if final.split(END)[0] != text.split(END)[0] or final.splitlines().count(PARK_MOVE) != 1:
            raise ValueError("Changed trial or missing bed park")
    return dict(trial=trial, source=str(path), artifact=str(artifact), sha256=sha256(artifact.read_bytes()).hexdigest(),
                printed_layers=0, park_z_mm=256, print_options=purge_start_options(), will_publish=False)


def saved_parts(side, root=None):
    """Read reusable workstation settings. No printer, motor, or network I/O."""
    if side not in ("left", "right"):
        raise ValueError("Choose left or right")
    folder = (Path(root) if root else Path(__file__).resolve().parents[2]) / "memory/lerobot/x2d-purge-only"
    data = json.loads((folder / "preset.json").read_text())
    plate, cooling = data["plate"], data["cooling"]
    source = folder / plate["source"]
    if sha256(source.read_bytes()).hexdigest() != plate["sha256"]:
        raise ValueError("Saved purge plate changed")
    with zipfile.ZipFile(source) as archive:
        body, marker, _ = _checked_plate(archive).partition("\n;======== X2D end gcode ==========\n")
    if not marker or purge_trial_lift(body.splitlines()) is None:
        raise ValueError("Expected a zero-layer X2D purge plate")
    if cooling["bed_c"] != PARK_BED_C or cooling["park_z_mm"] != 256:
        raise ValueError("Saved cooling settings differ from the installed X2D park")
    return {
        "printer_profile_id": data["printers"][side],
        "plate": dict(bambu_artifact_path=str(source), plate_id=plate["plate_id"], material=plate["material"]),
        "start_options": data["start_options"],
        "finish": {"post_print_action": cooling["post_print_action"]},
        "cooling": {"monitored_park": cooling["monitored_park"]},
        "motion": data["motion"][side],
        "sequence": data["motion"]["sequence"],
    }


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("source", nargs="?")
    mode.add_argument("--saved-side", choices=("left", "right"), help="Read the saved X2D preset without starting equipment")
    args = parser.parse_args()
    parts = saved_parts(args.saved_side) if args.saved_side else prepare(args.source, Path(__file__).resolve().parents[2])
    print(json.dumps(parts, indent=2))
