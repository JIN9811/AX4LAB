"""The active plan is a display-only projection. No media or device I/O."""
from copy import deepcopy
import json

import pytest
from app.control.setup import PlanningSetup
from app.planning_display import PlanningDisplay
from orchestrator.state import Mode, OrchestratorState, Stage

pytestmark = pytest.mark.usefixtures("handoff_no_external")


class Display(PlanningSetup, PlanningDisplay):
    def _ensure_orchestrator_supervisor_baseline(self):
        return self._state

    def _planning_setup_projection(self):
        return {}

    def _planning_pending_request(self):
        return None

    def _planning_module_approval(self):
        return None


def card(spec):
    host = Display()
    host._state = OrchestratorState(run_id="run-a", experiment_id="exp", mode=Mode.LIVE, stage=Stage.SPECIMEN,
                                    current_experiment_spec=spec, is_paused=True)
    original = host._state.model_copy(deep=True)
    result = host._planning_state_payload()["current_experiment_spec"]
    assert host._state == original
    return result


URL = "/api/runs/run-a/artifact-file/design_geometry/part/final-" + "b"*32 + "/preview.png"
PARAMS = dict(x_mm=50., y_mm=50., z_mm=50., speed_mm_min=50., end_displacement_mm=35., load_range_kgf=2000)


@pytest.mark.parametrize("existing", [True, False])
def test_active_plan_retains_reference_geometry_and_only_method_values(existing):
    shape = dict(geometry_id="gyroid", representation="sheet", specimen_size_mm=[50]*3,
                 parameters=dict(cell_size_mm=10., wall_thickness_mm=.8, top_cap_enabled=False, bottom_cap_enabled=False))
    spec = dict(specimen_id="part", geometry_request=shape, geometry_type="gyroid", material="PLA+",
                specimen_size_mm=[50]*3, geometry_role="reference_only", existing_specimen=existing,
                preview_image_url=URL, preview_image_path="/home/SECRET/private.png",
                geometry_result=dict(raw="SECRET"*30000), qm100t_trial=dict(profile_id="utm",
                    parameters=dict(PARAMS, operator="SECRET", internal=42), confirmed=True, test_no="SECRET"))
    before = deepcopy(spec)
    shown = card(spec)
    assert shown["preview_image_url"] == URL
    assert shown["qm100t_trial"] == {"parameters":PARAMS}
    assert shown["geometry_request"] == shape and shown["equipment_profile_id"] == "utm"
    for key in ("geometry_type", "material", "geometry_role", "existing_specimen", "specimen_size_mm"):
        assert shown[key] == spec[key]
    assert "SECRET" not in json.dumps(shown) and len(json.dumps(shown)) < 1024
    shown["geometry_request"]["parameters"]["cell_size_mm"] = 99
    assert before == spec and "qm100t_trial" not in Display._planning_display_spec(spec)


@pytest.mark.parametrize("url", [URL.replace("run-a","run-b"), URL.replace("/part/","/other/"),
    URL.replace("/part/","/%2e%2e/"), URL + "?private=SECRET", "/tmp/private.png",
    "https://example.test/preview.png", URL.replace("preview.png","../../preview.png"), ["invalid"]])
def test_reject_unrelated_or_external_preview(url):
    assert "preview_image_url" not in card(dict(specimen_id="part", preview_image_url=url))


def test_scoped_planning_artifact_and_catalog_parameters():
    url = "/api/planning/artifacts/run-a/part/specimen_preview.png"
    request = dict(geometry_id="spinodoid", seed=42, parameters=dict(cone_angles_deg=[90,0,30],solid_fraction=.35))
    result = card(dict(specimen_id="part",geometry_request=request,preview_image_url=url))
    assert result["preview_image_url"] == url and result["geometry_request"] == request
    assert card(dict(run_id="run-b", specimen_id="part", material="other", preview_image_url=url)) == {}


def test_oversize_or_private_values_are_not_republished():
    params = dict(cell_size_mm=0, capture_path="/tmp/SECRET.png", debug=["SECRET"]*10000, password="SECRET")
    spec = dict(specimen_id="part", geometry_request=dict(parameters=params, preview_image_path="SECRET"),
                design_evaluation=dict(locked_parameters=dict(geometry_request=dict(parameters=params))),
                material="PLA"*4000, geometry_role="../SECRET", existing_specimen="true",
                qm100t_trial=dict(parameters=dict(speed_mm_min=float("inf"),x_mm=True,load_range_kgf="2000")))
    shown = card(spec)
    assert shown["geometry_request"]["parameters"] == {"cell_size_mm":0}
    assert "SECRET" not in json.dumps(shown) and len(json.dumps(shown)) < 1024
    assert not {"qm100t_trial","geometry_role","material","existing_specimen"}.intersection(shown)
