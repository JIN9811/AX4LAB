"""Ordinary controller → real registered Design graph → existing handoff, no devices."""
from copy import deepcopy
import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from agents.design.module import DESIGN_MODULE
from agents.design.agent import DesignAgent
from app.controller import MainController
from orchestrator.state import Mode, OrchestratorState
from tests.integration.test_design_workspace_agent import context


@pytest.mark.asyncio
@pytest.mark.parametrize("geometry", ["spinodoid", "voronoi"])
async def test_ordinary_request_generates_and_planning_reuses_exact_artifact(context, geometry):
    c = MainController.__new__(MainController)
    c._paths = context.paths
    c._deps = SimpleNamespace(agent_context=context, run_root=context.paths.run_root)
    c._state = OrchestratorState(run_id="ordinary-geometry", experiment_id="ordinary-geometry", mode=Mode.TEST)
    c._planning_session_id = c._state.active_session_id
    # The stochastic crop must itself be connected; default seed 42 is verified
    # for the 30 mm cube. A smaller disconnected crop is tested separately below.
    size = [30,30,30] if geometry == "spinodoid" else [20,25,30]
    inputs = {"geometry_type":geometry, "geometry_parameters":{}, "specimen_size_mm":size,
              "resolution":96, "seed":42, "material":"PLA"}
    admitted = c._publish_orchestrator_design_contract(inputs, cycle_index=1, total_cycles=1)
    c._state.current_experiment_spec = {"constraints": admitted}
    result = await DESIGN_MODULE.factory().run(c._state, context)
    assert result.success, result
    spec = result.data["experiment_spec"]
    adapted = c._build_planning_spec(base_spec=spec, constraints=admitted)
    reconciled = DesignAgent.reconcile_planning_evidence(spec, adapted)
    assert reconciled["candidate_fingerprint"] == spec["candidate_fingerprint"]
    assert reconciled["design_evaluation"]["validity"]["status"] == "pass"
    assert reconciled["specimen_size_mm"] == size
    artifacts = c._write_planning_artifacts(reconciled)
    original = Path(spec["geometry_result"]["stl_path"])
    archived = Path(artifacts["stl_path"])
    assert hashlib.sha256(archived.read_bytes()).hexdigest() == hashlib.sha256(original.read_bytes()).hexdigest()
    assert Path(artifacts["preview_image_path"]).suffix == ".png"
    assert c.planning_artifact_path(c._state.run_id, spec["specimen_id"], "specimen_preview.png") == Path(artifacts["preview_image_path"])
    assert len(context.tools.calls) == 1
    bad = deepcopy(reconciled)
    bad["geometry_receipt"]["artifacts"]["stl"]["sha256"] = "invalid"
    with pytest.raises(ValueError, match="verified|receipt"):
        c._write_planning_artifacts(bad)
    bad_preview = deepcopy(reconciled)
    bad_preview["geometry_result"]["preview_image_path"] = str(original.with_name("absent.png"))
    with pytest.raises(ValueError, match="preview|render"):
        c._write_planning_artifacts(bad_preview)
    Path(spec["geometry_result"]["preview_image_path"]).write_bytes(b"corrupted image")
    with pytest.raises(ValueError, match="preview|render"):
        c._write_planning_artifacts(reconciled)


@pytest.mark.asyncio
async def test_disconnected_crop_is_rejected_without_substituting_another_shape(context):
    state = OrchestratorState(run_id="bad-crop", experiment_id="bad-crop", mode=Mode.TEST,
        current_experiment_spec={"geometry_type":"spinodoid", "specimen_size_mm":[20,25,30],
                                 "seed":42, "resolution":96})
    with pytest.raises(ValueError, match="disconnected_components"):
        await DESIGN_MODULE.factory().run(state, context)
    assert state.current_experiment_spec["geometry_type"] == "spinodoid"
    assert len(context.tools.calls) == 1
