"""Replay the final BO request through the installed orchestrator, Design graph and Workspace."""

from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

from agents.bo.agent import BOAgent
from agents.bo.final_report import _publish_final
from app import bootstrap
from app import next_design as nd
from app import result_continuation as rc
from orchestrator.state import Stage
from tests.integration import native_loop_wire
from tests.unit.test_next_design import finish
from utils import compute_pool
from utils.printing_requirements import file_digest
from utils.runtime_paths import current_paths


async def test_followup_uses_real_graph_and_geometry_tool(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTONOMOUS_BACKEND", "vllm")
    monkeypatch.setenv("AUTONOMOUS_USE_REAL_LLM_IN_TEST", "1")
    monkeypatch.setenv("AUTONOMOUS_ALLOW_MOCK_FALLBACK", "0")
    config = bootstrap._load_configs()
    native_loop_wire.configure(config)
    monkeypatch.setattr(bootstrap, "_load_configs", lambda *a, **kw: deepcopy(config))
    paths = replace(
        current_paths(),
        repository_root=tmp_path,
        workspace_root=tmp_path / "workspace",
        run_root=tmp_path / "runs",
        memory_root=tmp_path / "memory",
        artifact_root=tmp_path / "artifacts",
        output_root=tmp_path / "outputs",
        source_inbox_root=tmp_path / "source_inbox",
        user_file_root=tmp_path / "user_files",
        log_root=tmp_path / "logs",
    )
    c = bootstrap.load_runtime(paths=paths)
    guard = SimpleNamespace()
    native_loop_wire.attach(c, guard, monkeypatch, paths)
    fixture, proof = finish(paths.run_root)
    s = c._state = fixture._state
    s.active_session_id = "controlled-session"
    c._run_owner_catalog()
    c._append_planning_message = AsyncMock()
    c._broadcast_event = AsyncMock()
    original = c._deps.agent_context.tools.call
    calls = []

    def only_geometry(name, payload):
        assert name == "geometry.generate_metamaterial_stl", name
        calls.append(name)
        return original(name, payload)

    monkeypatch.setattr(c._deps.agent_context.tools, "call", only_geometry)
    s.loop_count, s.stage = 0, Stage.BO
    # Model transport only is synthetic. Use the real terminal BO publisher.
    observation = dict(
        run_id="run",
        experiment_id="experiment",
        specimen_id="part",
        parameters={},
        sha256=proof["csv_sha256"],
        score=1.45,
        unit="MJ/m3",
        metric_name="energy_density_50pct_MJ_per_m3",
        observation_id="point-1",
    )
    result = await _publish_final(
        BOAgent(),
        s,
        BOAgent.defaults(),
        {},
        {},
        {},
        observation,
        {},
        {},
        [],
        run_root=paths.run_root,
        supplied=True,
    )
    assert result.success
    decision = result.data["bo_result"]["decision"]
    assert decision["design_only"]["used_as_training_point"] is False
    folder = paths.run_root / s.run_id
    proof["bo_sha256"] = file_digest(folder / "bo/bo_decision.json")
    s.loop_count, s.stage = 1, Stage.COMPLETE
    s.active_goal = "Measure supplied specimen and develop an independent Gyroid design."
    monkeypatch.setattr(rc, "completion", lambda root, rid: proof)
    assert not compute_pool.compute_enabled()
    compute_pool.configure_compute_pool(1)
    before = s.model_dump()
    try:
        await nd.complete(c)
        preview = s.run_metadata[nd.KEY]
        assert preview["status"] == "ready", (
            preview,
            guard.native_wire.rows,
            guard.native_wire.errors,
        )
        assert calls == ["geometry.generate_metamaterial_stl"]
        assert ("design", "accept_candidate") in guard.native_wire.rows
        assert any(name == "orchestrator" for name, _ in guard.native_wire.rows)
        assert not preview["print_scheduled"]
        assert (folder / preview["artifact"]).exists()
        assert file_digest(folder / preview["artifact"]) == preview["stl_sha256"]
        assert preview["agent"] == "design_agent" and preview["decision"] == "accepted"
        assert (folder / preview["image"]).is_file()
        assert len(list(folder.glob("runtime/loops/*/design_agent/attempt-*/result.json"))) == 1
        assert not list(folder.glob("runtime/loops/*/specimen_agent"))
        assert not list(folder.rglob("*.3mf"))
        assert s.run_metadata.pop(nd.KEY)["status"] == "ready"
        assert s.model_dump() == before
        await nd.complete(c)
        assert calls == ["geometry.generate_metamaterial_stl"]
        assert s.run_metadata[nd.KEY] == preview
        (folder / preview["artifact"]).write_bytes(b"tampered")
        await nd.complete(c)
        assert s.run_metadata[nd.KEY]["status"] == "unavailable"
        assert calls == ["geometry.generate_metamaterial_stl"]
    finally:
        compute_pool.close_compute_pool()
