"""The design contract preserves connected legacy output and all raw fragments."""
import hashlib

import pytest


def test_fifty_mm_sheet_uses_required_adaptive_grid_not_gui_resolution_cap(tmp_path):
    from workspaces.design.catalog import DesignCatalog
    from workspaces.design.engine import generate_geometry
    receipt = generate_geometry({
        'module_id':'metamaterial_unit_cell_designer', 'geometry_id':'gyroid',
        'provider_version':'1.0.0', 'representation':'sheet',
        'parameters':{'cell_size_mm':10, 'wall_thickness_mm':.8},
        'specimen_size_mm':[50,50,50], 'resolution':128, 'boundary_cleanup':True,
    }, tmp_path/'sheet50', identity={}, catalog=DesignCatalog())
    assert receipt['checks']['ok'] and receipt['checks']['watertight']
    assert receipt['checks']['component_count'] == 1
    assert receipt['provider_metadata']['legacy']['tpms_resolution'] == [189]*3
    assert receipt['provider_metadata']['grid_shape'] == [189]*3
    assert receipt['provider_metadata']['legacy']['target_wall_thickness_mm'] == .8
    assert receipt['request']['parameters']['cell_size_mm'] == 10
    assert receipt['request']['resolution'] == 128
    assert receipt['bounds_mm'] == [[-25]*3,[25]*3]
    assert (tmp_path/'sheet50/geometry.stl').stat().st_size > 84
    report = receipt['provider_metadata']['boundary_cleanup']
    assert report['removed_components'] == 2
    assert 0 < report['removed_volume_fraction'] <= .001
    assert receipt['artifacts']['original_stl']['sha256'] != receipt['artifacts']['stl']['sha256']


def sheet(**parameters):
    return dict(module_id='metamaterial_unit_cell_designer', geometry_id='gyroid',
                provider_version='1.0.0', representation='sheet', specimen_size_mm=[10]*3,
                resolution=48, parameters=parameters)


def test_sheet_fragment_policy_starts_with_the_same_uncut_original(tmp_path):
    from mcp_tools.mesh_quality import inspect_stl
    from workspaces.design.catalog import DesignCatalog
    from workspaces.design.engine import generate_geometry
    catalog = DesignCatalog()
    request = sheet(cell_size_mm=5, wall_thickness_mm=.8)
    with pytest.raises(ValueError, match='disconnected_components'):
        generate_geometry(request, tmp_path/'strict', identity={}, catalog=catalog)
    strict = tmp_path/'strict/geometry.stl'
    assert inspect_stl(strict)['disconnected_components'] == 3
    assert not (tmp_path/'strict/receipt.json').exists()
    receipt = generate_geometry({**request, 'boundary_cleanup':True}, tmp_path/'clean',
                                identity={}, catalog=catalog)
    original = tmp_path/'clean/geometry_original.stl'
    assert original.read_bytes() == strict.read_bytes()
    digest = hashlib.sha256(original.read_bytes()).hexdigest()
    legacy = receipt['provider_metadata']['legacy']
    assert legacy['stl_sha256'] == receipt['artifacts']['original_stl']['sha256'] == digest
    assert legacy['connected_component_count_after_cleanup'] == 3
    assert legacy['removed_disconnected_component_count'] == 0
    removed = receipt['provider_metadata']['boundary_cleanup']
    assert removed['removed_components'] == 2
    assert removed['removed_volume_mm3'] == pytest.approx(inspect_stl(strict)['volume_mm3'] - receipt['volume_mm3'])
    assert receipt['checks']['component_count'] == 1


def test_sheet_cleanup_refuses_large_clipped_components(tmp_path):
    from mcp_tools.mesh_quality import inspect_stl
    from workspaces.design.catalog import DesignCatalog
    from workspaces.design.engine import generate_geometry
    request = sheet(cell_size_mm=9, wall_thickness_mm=.8)
    with pytest.raises(ValueError, match='disconnected_components'):
        generate_geometry({**request, 'boundary_cleanup':True}, tmp_path/'large',
                          identity={}, catalog=DesignCatalog())
    raw = tmp_path/'large/geometry_original.stl'
    assert inspect_stl(raw)['disconnected_components'] == 3
    assert raw.read_bytes() == (tmp_path/'large/geometry.stl').read_bytes()


def test_sheet_zero_cap_even_with_switches_on_is_uncapped(tmp_path):
    from workspaces.design.catalog import DesignCatalog
    from workspaces.design.engine import generate_geometry
    catalog = DesignCatalog()
    normal = generate_geometry(sheet(cell_size_mm=6), tmp_path/'off', identity={}, catalog=catalog)
    on = generate_geometry(sheet(cell_size_mm=6, top_cap_enabled=True, bottom_cap_enabled=True,
                                 skin_thickness_mm=0), tmp_path/'zero', identity={}, catalog=catalog)
    assert on['request']['parameters']['top_cap_enabled'] is True
    assert on['provider_metadata']['legacy']['cap_skin_applied'] is False
    assert on['artifacts']['stl'] == normal['artifacts']['stl']


@pytest.mark.parametrize('height,skin,layers', [(6, .1, 2), (30, 10, 26)])
def test_sheet_positive_cap_uses_requested_voxel_planes(tmp_path, height, skin, layers):
    from workspaces.design.catalog import DesignCatalog
    from workspaces.design.engine import generate_geometry
    req = sheet(cell_size_mm=7, wall_thickness_mm=1.2, top_cap_enabled=True, skin_thickness_mm=skin)
    # 75 intervals: 0.08 or 0.4 mm between samples, including the top plane.
    req.update(specimen_size_mm=[6,6,height], resolution=76)
    receipt = generate_geometry(req, tmp_path/'cap', identity={}, catalog=DesignCatalog())
    legacy = receipt['provider_metadata']['legacy']
    assert legacy['cap_skin_thickness_mm'] == skin
    assert legacy['top_cap_voxel_layer_count'] == layers
    assert legacy['bottom_cap_voxel_layer_count'] == 0


@pytest.mark.parametrize('bottom,skin', [(True, 5), (False, 11)])
def test_sheet_caps_must_leave_room_for_the_sheet(bottom, skin):
    from workspaces.design.catalog import DesignCatalog
    from workspaces.design.engine import normalize_request
    with pytest.raises(ValueError, match='skin_thickness_mm'):
        normalize_request(sheet(top_cap_enabled=True, bottom_cap_enabled=bottom,
                                skin_thickness_mm=skin), DesignCatalog())


def test_sheet_sampling_budget_accepts_writer_limit_but_rejects_silent_clamping():
    from workspaces.design.catalog import DesignCatalog
    from workspaces.design.engine import normalize_request
    base = {'module_id':'metamaterial_unit_cell_designer', 'geometry_id':'gyroid',
            'provider_version':'1.0.0', 'representation':'sheet',
            'parameters':{'cell_size_mm':10, 'wall_thickness_mm':.6}, 'resolution':128}
    catalog = DesignCatalog()
    # 51*3/.6+1 = 256, exactly the existing writer's finite sampling limit.
    assert normalize_request({**base,'specimen_size_mm':[51]*3}, catalog)['resolution'] == 128
    with pytest.raises(ValueError, match='257.*256'):
        normalize_request({**base,'specimen_size_mm':[51.1]*3}, catalog)
    # The public base-resolution input contract is not widened for other paths.
    with pytest.raises(ValueError, match='resolution'):
        normalize_request({**base,'resolution':256}, catalog)


@pytest.mark.parametrize("cell", [5., 10.])
@pytest.mark.parametrize("wall", [.6, 1.2])
@pytest.mark.parametrize("caps,angle", [(False, 0.), (True, 27.)])
def test_legacy_adapter_matches_writer_except_for_implicit_fragment_removal(tmp_path, cell, wall, caps, angle):
    from mcp_tools.tpms_geometry import write_smooth_gyroid_stl
    from workspaces.design.catalog import DesignCatalog
    from workspaces.design.engine import generate_geometry
    direct = tmp_path / "old.stl"
    old = write_smooth_gyroid_stl(stl_path=direct, name="geometry", specimen_size_mm=[10.]*3,
        wall_thickness_mm=wall, cell_size_mm=cell, orientation_deg=angle, resolution=48,
        top_cap_enabled=caps, bottom_cap_enabled=caps, skin_thickness_mm=.8)
    request = {"module_id": "metamaterial_unit_cell_designer", "geometry_id": "gyroid",
        "provider_version": "1.0.0", "representation": "sheet", "specimen_size_mm": [10]*3,
        "orientation_deg": [0, 0, angle], "resolution": 48, "quality": "final",
        "parameters": {"cell_size_mm": cell, "wall_thickness_mm": wall,
                       "top_cap_enabled": caps, "bottom_cap_enabled": caps, "skin_thickness_mm": .8}}
    # These finite crops have two disconnected corner pieces. Direct legacy
    # callers keep their old behavior; a strict workspace request must reject.
    if not caps and (wall == .6 or cell == 10):
        assert old["removed_disconnected_component_count"] == 2
        with pytest.raises(ValueError, match="disconnected_components"):
            generate_geometry(request, tmp_path / "new", identity={}, catalog=DesignCatalog())
        return
    receipt = generate_geometry(request, tmp_path / "new", identity={}, catalog=DesignCatalog())
    assert receipt["provider_metadata"]["legacy"] == old
    assert (tmp_path / "new" / receipt["artifacts"]["stl"]["basename"]).read_bytes() == direct.read_bytes()
    assert receipt["checks"]["stl_reload"] == "passed"
    assert receipt["ok"]


def test_legacy_adapter_does_not_silently_drop_xy_orientation_or_clamp_dimensions():
    from workspaces.design.catalog import DesignCatalog
    from workspaces.design.engine import normalize_request
    base = {"module_id": "metamaterial_unit_cell_designer", "geometry_id": "gyroid", "provider_version": "1.0.0"}
    for overrides in [{"orientation_deg": [5, 0, 0]}, {"specimen_size_mm": [.5, 10, 10]},
                      {"parameters": {"wall_thickness_mm": 3., "cell_size_mm": 5.}}]:
        with pytest.raises(ValueError):
            normalize_request({**base, **overrides}, DesignCatalog())


def test_tool_adapter_preserves_nested_request_receipt_and_unknown_mass(tmp_path):
    from workspaces.design.tool_adapter import generate_tool
    req = {"module_id": "metamaterial_unit_cell_designer", "geometry_id": "gyroid",
           "provider_version": "1.0.0", "specimen_size_mm": [10]*3, "quality": "final", "resolution": 48,
           "boundary_cleanup": True}
    result = generate_tool({"geometry_request": req, "output_dir": str(tmp_path / "tool"),
                            "run_id": "r1", "specimen_id": "s1"})
    assert result["ok"]
    assert result["geometry_receipt"]["request"]["geometry_id"] == "gyroid"
    assert result["geometry_receipt"]["identity"] == {"run_id": "r1", "specimen_id": "s1"}
    assert result["estimated_mass_g"] is None
    assert result["geometry_hash"] == result["geometry_receipt"]["request_sha256"]
    assert result["preview_image_path"] == ""
    assert result["geometry_report"]["geometry_receipt"] == result["geometry_receipt"]
    with pytest.raises(ValueError, match="output_dir"):
        generate_tool({"geometry_request": req})


@pytest.mark.parametrize("quality,flag,error", [("final", True, "CPU pool"),
    ("preview", "yes", "boolean"), ("preview", True, "CPU pool")])
def test_preview_render_requires_explicit_quality_flag_and_cpu_pool(tmp_path, quality, flag, error):
    from workspaces.design.tool_adapter import generate_tool
    request = {"module_id": "metamaterial_unit_cell_designer", "geometry_id": "simple_cubic",
               "provider_version": "1.0.0", "quality": quality}
    output = tmp_path / "preview"
    with pytest.raises(ValueError, match=error):
        generate_tool({"geometry_request": request, "output_dir": str(output), "render_preview": flag})
    assert not output.exists()
