"""Structure descriptions are validated catalog data shared with agent contracts."""
import json
import shutil

import pytest

from workspaces.design.catalog import DEFAULT_ROOT, DesignCatalog
from workspaces.design.contracts import geometry_input_contract


def installed(tmp_path, labels):
    module = 'airless_tire_designer'
    shutil.copytree(DEFAULT_ROOT / module, tmp_path / module)
    path = tmp_path / module / 'geometries/airless_straight/module.yaml'
    descriptor = json.loads(path.read_text())
    descriptor['representation_labels'] = labels
    path.write_text(json.dumps(descriptor))
    return DesignCatalog(tmp_path)


def test_agent_contract_names_the_same_structure_as_the_catalog(tmp_path):
    cat = installed(tmp_path, {'planar_extruded': 'Extruded wall'})
    rec = cat.geometries[('airless_tire_designer', 'airless_straight')]
    contract = geometry_input_contract(cat, rec)
    assert contract['representation_labels'] == {'planar_extruded': 'Extruded wall'}
    assert contract['representation'] == contract['request_template']['representation']


def test_agent_sections_only_reference_fields_in_the_selected_structure():
    cat = DesignCatalog()
    rec = cat.geometries[('airless_tire_designer', 'airless_tpms_gyroid')]
    contract = geometry_input_contract(cat, rec, 'network_positive')
    fields = {field['key'] for field in contract['parameters']}
    section_keys = {key for section in contract['parameter_sections'] for key in section['fields']}
    assert section_keys <= fields
    assert 'wall_thickness_mm' not in section_keys


@pytest.mark.parametrize('labels', [[], {'made_up': 'Solid'}, {'planar_extruded': ''}, {'planar_extruded': 12}])
def test_malformed_structure_labels_cannot_offer_a_nonexistent_mode(tmp_path, labels):
    cat = installed(tmp_path, labels)
    assert ('airless_tire_designer', 'airless_straight') not in cat.geometries
    assert cat.errors
