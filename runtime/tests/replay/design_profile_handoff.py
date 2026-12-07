"""Replay the accepted inputs exported by the Live API integration test in a CPU-only worker."""
import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from agents.design.agent import DesignAgent
from agents.design.module import DESIGN_MODULE
from app.controller import MainController
from orchestrator.state import Mode, OrchestratorState, Stage
from tests.integration.test_design_workspace_agent import context, prepare_to_handoff
from workspaces.design.profiles import Store


@pytest.mark.asyncio
async def test_replay_accepted_workspace_profile(context, tmp_path):
    captured = json.loads(Path(os.environ["AX4LAB_DESIGN_TEST_CAPTURE"]).read_text())
    profile = captured["profile"]
    inputs = captured["constraints"]
    assert (inputs["design_profile_id"], inputs["design_profile_revision"]) == (profile["id"], profile["revision"])
    store = Store(context.paths.memory_root / "design_workspace")
    store.save({**store.data, "profiles": {profile["id"]: profile}})
    c = MainController.__new__(MainController)
    c._planning_session_id = None
    c._paths = context.paths
    c._deps = SimpleNamespace(agent_context=context, run_root=context.paths.run_root)
    state = c._state = OrchestratorState(run_id=captured["run_id"], experiment_id=captured["experiment_id"],
        active_goal=captured["goal"], mode=Mode.TEST, stage=Stage.DESIGN)
    admitted = c._publish_orchestrator_design_contract(inputs, cycle_index=1, total_cycles=1)
    state.current_experiment_spec = {"constraints": admitted}
    result = await DESIGN_MODULE.factory().run(state, context)
    assert result.success, result.summary
    selected = result.data["handoff_packet"]["experiment_spec"]
    receipt = selected["geometry_receipt"]
    assert receipt["request"] == profile["request"]
    identity = receipt["identity"]
    assert (identity["design_profile_id"], identity["design_profile_revision"]) == (profile["id"], profile["revision"])
    assert identity["run_id"] == captured["run_id"]
    adapted = c._build_planning_spec(base_spec=selected, constraints=admitted)
    state.current_experiment_spec = DesignAgent.reconcile_planning_evidence(selected, adapted)
    archive = c._write_planning_artifacts(state.current_experiment_spec)
    state.stage = Stage.SPECIMEN
    handoff = prepare_to_handoff(state, context)
    checksum = receipt["artifacts"]["stl"]["sha256"]
    assert handoff["experiment_spec"]["geometry_receipt"] == receipt
    assert handoff["geometry_result"]["stl_path"] == selected["geometry_result"]["stl_path"]
    for path in (archive["stl_path"], handoff["geometry_result"]["stl_path"]):
        with Path(path).open("rb") as stream:
            assert hashlib.file_digest(stream, "sha256").hexdigest() == checksum
    assert [name for name, _ in context.tools.calls] == [
        "geometry.generate_metamaterial_stl", "geometry.check_mesh_quality", "geometry.check_manufacturability",
    ]
    (tmp_path / "accepted-result.json").write_text(json.dumps({
        "run": state.run_id, "profile": profile["id"], "revision": profile["revision"],
        "geometry": selected["geometry_type"], "dimensions_mm": selected["specimen_size_mm"],
        "request_sha256": receipt["request_sha256"], "source_fingerprint": receipt["source_fingerprint"],
        "stl_sha256": checksum, "bytes": receipt["artifacts"]["stl"]["size_bytes"],
        "candidate": selected["candidate_id"], "specimen": selected["specimen_id"],
        "mesh": handoff["mesh_result"]["mesh_status"], "manufacturability": handoff["manufacturability_result"]["manufacturability_status"],
    }, indent=2))
