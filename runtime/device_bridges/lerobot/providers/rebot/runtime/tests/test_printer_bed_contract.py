"""Shared mesh datum reaches perception once, in printer-local coordinates."""
import json
from pathlib import Path

import numpy as np
import pytest

import grasp_search_surfaces as surfaces


def test_legacy_workcell_without_generated_contract_retains_its_datum(tmp_path):
    old = surfaces.load_bed_kinematics(tmp_path / 'not-generated.json')
    assert old == {'bed_center_y_m': -.010, 'bed_zero_surface_height_mm': 342.2, 'bed_size_m': .256}


def test_generated_contract_overrides_legacy_datum(tmp_path):
    path = tmp_path / 'printer-kinematics.json'
    contract = {'bed_center_y_m': -.048, 'bed_zero_surface_height_mm': 342.2, 'bed_size_m': .256}
    path.write_text(json.dumps(contract))
    assert surfaces.load_bed_kinematics(path) == contract


def test_rotated_body_bed_surface_applies_assembly_offset_once(monkeypatch):
    monkeypatch.setattr(surfaces, 'BED_CENTER_Y', -.048)
    body = np.array([[0., -1., 0., .8], [1., 0., 0., -.25],
                     [0., 0., 1., .1], [0., 0., 0., 1.]])
    layout = {'revision': 2, 'entities': [
        {'id': 'printer_right', 'world_transform': body.tolist(), 'state': {'bed_down_mm': 200.}},
    ]}
    result = surfaces.search_surfaces(layout, {}, {}, (.9, .7), 1.)['printer_right']
    # Local forward (-Y) maps to world +X under this 90-degree rotation.
    assert result.pose[:3, 3] == pytest.approx([.848, -.25, .2422])
    assert result.pose[:3, :3] == pytest.approx(body[:3, :3])
    assert layout['entities'][0]['world_transform'] == body.tolist()


def test_runtime_values_match_generated_mesh_datum():
    path = Path(surfaces.__file__).resolve().parents[1] / 'assets/ax4lab-scene/printer-kinematics.json'
    contract = json.loads(path.read_text())
    assert surfaces.BED_CENTER_Y == pytest.approx(
        (contract['source_bed_center_y_mm'] + contract['bed_assembly_y_offset_mm']) / 1000.)
    assert surfaces.BED_ZERO_MM == contract['bed_zero_surface_height_mm']
    assert surfaces.BED_SIZE == contract['bed_size_m']
