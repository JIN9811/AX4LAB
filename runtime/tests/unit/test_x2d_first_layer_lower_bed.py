"""First-layer preparation cannot send a command or inherit auto-ejection."""

import hashlib
import json
import zipfile
from pathlib import Path

import pytest

from device_bridges.printer_fleet.providers.bambu_autoejection import PARK_MOVE, SCHEMA_MARKER
from tests.unit.test_x2d_pre_eject_cleanup import END

PLATE = "Metadata/plate_1.gcode"
FIRST = """; CHANGE_LAYER
; Z_HEIGHT: 0.2
M73 L1
M991 S0 P0 ;notify layer change
G90
M83
G1 X110 Y110 Z0.2 E1 F1200
G1 X120 Y130 E1 F1200
"""
FULL = (
    "; total layer number: 2\n"
    + FIRST
    + """; CHANGE_LAYER
; Z_HEIGHT: 0.4
M73 L2
M991 S0 P1 ;notify layer change
G1 X135 Y140 Z0.4 E1 F1200
; close powerlost recovery
"""
    + END
)
XML = b'<config><plate><metadata key="support_used" value="false"/><layer_filament_lists><layer_filament_list filament_list="0" layer_ranges="0 1" /></layer_filament_lists></plate></config>'
PROFILE = {"printer_model": "Bambu Lab X2D", "enable_support": "0", "brim_type": "no_brim"}


def archive(tmp_path, text=FULL, profile=None, xml=XML, checksum=None, extra=False):
    path = tmp_path / "trial.gcode.3mf"
    with zipfile.ZipFile(path, "x") as z:
        z.writestr(PLATE, text)
        z.writestr(PLATE + ".md5", checksum or hashlib.md5(text.encode()).hexdigest())
        z.writestr("Metadata/slice_info.config", xml)
        z.writestr("Metadata/project_settings.config", json.dumps(profile or PROFILE))
        if extra:
            z.writestr("Metadata/plate_2.gcode", text)
    return path


def test_first_layer_is_a_separate_artifact_with_verified_lower_bed(tmp_path):
    from scripts.prepare_x2d_first_layer_lower_bed import prepare

    source = archive(tmp_path)
    original = source.read_bytes()
    data = prepare(source, tmp_path)
    assert source.read_bytes() == original
    path = Path(data["artifact"])
    assert data["source_sha256"] == hashlib.sha256(original).hexdigest()
    assert data["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert data["post_print_action"] == "lower_bed" and data["printed_layers"] == 1
    assert data["actual_print_height_mm"] == 0.2 and data["source_layers"] == 2
    assert data["manual_removal_required"] and not data["will_publish"]
    assert data["enable_support"] is False and data["estimates_scope"] == "full_source"
    assert json.loads((path.parent / "report.json").read_bytes()) == data
    with zipfile.ZipFile(path) as z:
        assert b'layer_ranges="0 0"' in z.read("Metadata/slice_info.config")
        body = z.read(PLATE)
        assert hashlib.md5(body).hexdigest() == z.read(PLATE + ".md5").decode().strip().lower()
        text = body.decode()
        assert FIRST in text and text.count("; CHANGE_LAYER") == 1
        assert "M73 L2" not in text and SCHEMA_MARKER not in text
        assert text.splitlines().count(PARK_MOVE) == 1


@pytest.mark.parametrize(
    "change",
    [
        {"text": FULL.replace("M73 L1", "M73 L2")},
        {"text": FULL.replace("X120 Y130", "X120 Y130 Z0.4")},
        {"text": FULL.replace("; total layer number: 2", "; total layer number: 20")},
        {"text": FULL.replace("M73 L1", "; FEATURE: Support\nM73 L1")},
        {"text": FULL.replace("G1 Z95 F600", "G1 X95 F600")},
        {"text": FULL.replace("M140 S0", "G1 X35 Y37 E1\nM140 S0")},
        {"text": FULL.replace("M73 L1", SCHEMA_MARKER + "\nM73 L1")},
        {"text": FULL.replace("G1 Z40 F900", "G1 Z0.1 F900")},
        {"checksum": "0" * 32},
        {"extra": True},
        {"xml": XML.replace(b"false", b"true")},
        {"xml": XML.replace(b"0 1", b"0 2")},
        {"profile": {**PROFILE, "enable_support": "1"}},
        {"profile": {**PROFILE, "brim_type": "outer_only"}},
        {"profile": {**PROFILE, "printer_model": "Other"}},
    ],
)
def test_conflicting_or_unverified_source_never_leaves_a_trial(tmp_path, change):
    from scripts.prepare_x2d_first_layer_lower_bed import prepare

    source = archive(tmp_path, **change)
    with pytest.raises(ValueError):
        prepare(source, tmp_path)
    assert list(tmp_path.rglob("*.3mf")) == [source]
    assert not list(tmp_path.rglob("report.json"))


def test_repeated_preparations_do_not_share_job_names_or_write_over_the_previous_output(tmp_path):
    from scripts.prepare_x2d_first_layer_lower_bed import prepare

    source = archive(tmp_path)
    one = prepare(source, tmp_path)
    two = prepare(source, tmp_path)
    assert one["sha256"] == two["sha256"]
    assert one["trial_id"] != two["trial_id"]
    assert Path(one["artifact"]).name != Path(two["artifact"]).name
    assert Path(one["artifact"]).read_bytes() == Path(two["artifact"]).read_bytes()
    assert all(Path(d["artifact"]).name.startswith(d["trial_id"]) for d in (one, two))
