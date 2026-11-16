"""Annular dimensions, independent discovery and typed agent inputs."""
from copy import deepcopy
import shutil
import pytest
import yaml
from workspaces.design.catalog import DesignCatalog, DEFAULT_ROOT
from workspaces.design.engine import normalize_request
from workspaces.design.contracts import geometry_input_contract

MODULE = "airless_tire_designer"
FAMILIES = ("straight", "curved", "sinusoidal", "honeycomb", "twisted", "crossed")

def request(family="straight", **changes):
    return {"module_id": MODULE, "geometry_id": "airless_" + family,
            "provider_version": "1.0.0", **changes}

def test_independent_module_order_and_catalog(tmp_path):
    catalog = DesignCatalog()
    assert not catalog.errors
    assert [m['id'] for m in catalog.modules][:2] == ['metamaterial_unit_cell_designer', MODULE]
    shutil.copytree(DEFAULT_ROOT / MODULE, tmp_path / MODULE)
    standalone = DesignCatalog(tmp_path)
    assert len(standalone.geometries) == 6
    for family in FAMILIES:
        assert normalize_request(request(family), standalone)['specimen_size_mm'] == [60., 60., 20.]

@pytest.mark.parametrize('family', FAMILIES)
def test_annular_request_derives_size(family):
    catalog = DesignCatalog()
    normalized = normalize_request(request(family), catalog)
    assert normalized['specimen_size_mm'] == [60., 60., 20.]
    changed = normalize_request(request(family, parameters={'outer_diameter_mm': 70, 'width_mm': 15}), catalog)
    assert changed['specimen_size_mm'] == [70., 70., 15.]
    assert normalize_request(changed, catalog) == changed
    contract = geometry_input_contract(catalog, catalog.resolve(MODULE, 'airless_' + family, '1.0.0'))
    assert contract['dimension_mode'] == 'annular'
    assert contract['design_dimension'] == ('3d' if family in ('twisted', 'crossed') else '2d')
    assert contract['request_template'] == normalized

@pytest.mark.parametrize('size', [None, [30, 30, 30], [60, 60, 19], [True, 60, 20]])
def test_explicit_conflicting_or_null_size_rejected(size):
    with pytest.raises(ValueError, match='specimen_size'):
        normalize_request(request(specimen_size_mm=size), DesignCatalog())

@pytest.mark.parametrize('changes', [
    {'parameters': {'wall_thickness_mm': 1}}, {'orientation_deg': [10, 0, 0]},
    {'parameters': {'inner_diameter_mm': 59}}, {'parameters': {'width_mm': 0}},
    {'parameters': {'spoke_count': True}}, {'parameters': {'spoke_thickness_mm': .01}},
])
def test_invalid_and_inactive_fields_rejected(changes):
    with pytest.raises(ValueError):
        normalize_request(request(**changes), DesignCatalog())

@pytest.mark.parametrize('key,value', [('design_dimension', '4d'), ('dimension_mode', 'command'),
    ('auxiliary_outputs', ['exe']), ('auxiliary_outputs', 'section_svg')])
def test_malformed_annular_metadata_excluded(tmp_path, key, value):
    shutil.copytree(DEFAULT_ROOT / MODULE, tmp_path / MODULE)
    path = tmp_path / MODULE / 'geometries/airless_straight/module.yaml'
    data = yaml.safe_load(path.read_text()); data[key] = value
    path.write_text(yaml.safe_dump(data))
    catalog = DesignCatalog(tmp_path)
    assert (MODULE, 'airless_straight') not in catalog.geometries
    assert catalog.errors

def test_legacy_request_and_module_unchanged():
    catalog = DesignCatalog()
    assert len([g for g in catalog.geometries.values() if g['module_id'] == 'metamaterial_unit_cell_designer']) == 14
    old = normalize_request({'module_id': 'metamaterial_unit_cell_designer', 'geometry_id': 'gyroid', 'provider_version': '1.0.0'}, catalog)
    assert old['specimen_size_mm'] == [30., 30., 30.]
    assert old['parameters']['wall_thickness_mm'] == .8

@pytest.mark.parametrize('family', FAMILIES)
def test_large_tire_is_admitted_without_changing_design_inputs(family):
    catalog = DesignCatalog()
    value = normalize_request(request(family, parameters={
        'outer_diameter_mm': 120, 'inner_diameter_mm': 80}), catalog)
    assert value['parameters']['outer_diameter_mm'] == 120
    assert value['parameters']['inner_diameter_mm'] == 80
    assert value['specimen_size_mm'] == [120, 120, 20]
    assert normalize_request(value, catalog) == value

def test_unaffordable_thin_large_tire_rejected_before_admission():
    with pytest.raises(ValueError, match='grid.*budget'):
        normalize_request(request(parameters={'outer_diameter_mm':200,
            'inner_diameter_mm':100, 'spoke_thickness_mm':.5}), DesignCatalog())

def test_twisted_axial_sampling_cannot_alias_into_straight_extrusion():
    from workspaces.design.engine import _sampling_shape
    catalog = DesignCatalog()
    req = request('twisted', parameters={'outer_diameter_mm':120,
        'inner_diameter_mm':80, 'width_mm':1, 'twist_deg':30})
    normalized = normalize_request(req, catalog)
    record = catalog.resolve(MODULE, 'airless_twisted', '1.0.0')
    assert _sampling_shape(record, normalized) == (201, 201, 54)
    req['parameters']['twist_deg'] = 90
    with pytest.raises(ValueError, match='grid.*budget'):
        normalize_request(req, catalog)
