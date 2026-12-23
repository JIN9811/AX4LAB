import pytest
from app.planning_display import PlanningDisplay


@pytest.mark.parametrize('options', [
    {'equipment_profile_id':'utm_lab'},
    {'qm100t_trial':{'profile_id':'utm_lab','parameters':{'operator':'x'}}},
    {'experiment_devices':{'utm':'utm_lab','robot':'private'}},
])
def test_display_retains_only_the_admitted_equipment_id(options):
    spec=dict(specimen_id="part",**options)
    assert PlanningDisplay._planning_display_spec(spec)==dict(specimen_id="part",equipment_profile_id="utm_lab")


@pytest.mark.parametrize("bad",["../etc","/windows","a\nb","x"*97,False,None,[],{"field":"x"}])
def test_only_safe_identifiers_are_exposed(bad):
    assert PlanningDisplay._planning_display_spec({"equipment_profile_id":bad})=={}
