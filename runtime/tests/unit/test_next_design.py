"""The end-of-run design artifact cannot spend another specimen or schedule a printer."""

from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app import next_design as nd
from app import result_continuation as rc
from app import workcell_review as wc
from orchestrator.state import Mode, Stage
from tests.unit.test_result_continuation import Tail

RANGES = dict(cell_size_bounds_mm=[5.0, 10.0], wall_thickness_bounds_mm=[0.6, 1.2])


def context():
    return dict(
        size=[50.0, 50.0, 50.0],
        existing_specimen=True,
        task={"task_id": "pickup"},
        removal={"task_id": "collect"},
        utm="press",
        cas_scale={"profile_id": "cas"},
        stages=[
            "design",
            "specimen",
            "vision",
            "manipulation",
            "equipment",
            "analysis",
            "knowledge",
            "bo",
            "guardian",
        ],
    )


def finish(tmp_path):
    c = Tail()
    s = c._state
    s.current_experiment_spec.update(
        existing_specimen=True, geometry_role="reference_only", specimen_size_mm=context()["size"]
    )
    s.stage, s.loop_count = Stage.COMPLETE, 1
    c._deps = SimpleNamespace(run_root=tmp_path)
    (tmp_path / s.run_id).mkdir(exist_ok=True, parents=True)
    boundary = s.run_metadata["orchestrator_planning_boundary"] = dict(key="plan-id")
    inputs = dict(
        next_design=nd.review(context(), nd.Exploration(**RANGES)), schedule=dict(limit=1)
    )
    wc.bind_run(c, boundary, inputs)
    s.run_metadata.update(
        bo_agent=dict(
            ok=True, optimization_phase="final_report", best_observation={"parameters": {}}
        ),
        fixture_release=dict(run_id="run", loop_id=0, specimen_id="part", released=True),
    )
    identity = dict(
        run_id="run",
        experiment_id="experiment",
        specimen_id="part",
        loop=0,
        csv_sha256="a" * 64,
        cycles=1,
        decision="continue",
        completed=["analysis", "knowledge", "bo"],
        guardian_sha256="b" * 64,
    )
    return c, identity


def advise(s):
    from agents.bo.agent import BOAgent
    from agents.bo.design_only import design_only_request

    obs = dict(
        run_id="run",
        experiment_id="experiment",
        specimen_id="part",
        observation_id="measured",
        sha256="a" * 64,
        parameters={},
    )
    draft = s.model_copy(deep=True, update={"loop_count": 0, "stage": Stage.BO})
    proposal = design_only_request(BOAgent(), draft, obs)
    s.run_metadata["bo_agent"]["decision"] = dict(observation=obs, design_only=proposal)


def test_review_is_explicit_bounded_and_has_no_device_options():
    args = dict(revision="a" * 64, confirmed=True, pending_id="ticket")
    assert wc.Confirmation(**args).next_design is None
    valid = wc.Confirmation(**args, next_design=RANGES)
    for change in [
        dict(wall_thickness_bounds_mm=[0.3, 0.7]),
        dict(cell_size_bounds_mm=[5.0, 5.0]),
        dict(cell_size_bounds_mm=[4.0, float("nan")]),
        dict(print=True),
        dict(specimens=2),
    ]:
        with pytest.raises(ValueError):
            wc.Confirmation(**args, next_design={**RANGES, **change})
    for change in [
        dict(removal=None),
        dict(stages=["design"]),
        dict(cas_scale=None),
        dict(utm=None),
    ]:
        with pytest.raises(ValueError):
            nd.review({**context(), **change}, valid.next_design)


@pytest.mark.parametrize(
    "field",
    [
        "run_id",
        "specimen_id",
        "experiment_id",
        "loop",
        "csv_sha256",
        "cycles",
        "decision",
        "completed",
    ],
)
def test_foreign_or_incomplete_proof_cannot_select_designer(tmp_path, field):
    c, identity = finish(tmp_path)
    with pytest.raises(ValueError):
        nd.plan(c._state, {**identity, field: "other"})
    assert not list((tmp_path / "run").iterdir())


@pytest.mark.parametrize(
    "case", ["removed", "pause", "error", "early", "stop", "test", "size", "tampered"]
)
def test_unfinished_run_never_previews(tmp_path, case):
    c, identity = finish(tmp_path)
    s = c._state
    if case == "removed":
        s.run_metadata["fixture_release"]["released"] = False
    if case == "pause":
        s.is_paused = True
    if case == "error":
        s.stage = Stage.ERROR
    if case == "early":
        s.loop_count = 0
    if case == "stop":
        s.safe_stop_requested = True
    if case == "test":
        s.mode = Mode.TEST
    if case == "size":
        s.current_experiment_spec["specimen_size_mm"] = [30, 30, 30]
    if case == "tampered":
        s.run_metadata["orchestrator_planning_boundary"]["key"] = "changed"
    with pytest.raises(ValueError):
        nd.plan(s, identity)


async def test_completion_calls_design_once_without_reentering_an_owner(tmp_path, monkeypatch):
    c, identity = finish(tmp_path)
    s = c._state
    s.stage, s.loop_count = Stage.VISION, 0
    advise(s)
    real = deepcopy(s.current_experiment_spec)
    monkeypatch.setattr(rc, "after_transition", AsyncMock())
    monkeypatch.setattr(rc, "completion", lambda root, rid: identity)
    seen = []

    async def publish(controller, run, proposal):
        seen.append(proposal)
        return dict(
            status="ready",
            run_id="run",
            artifact="next_design/geometry.stl",
            cell_size_mm=9.0,
            wall_thickness_mm=0.8,
            print_scheduled=False,
        )

    monkeypatch.setattr(nd, "publish", publish)
    await c._run_planning_loop_tail(real, resume_stage=Stage.VISION)
    assert len(seen) == 1 and s.stage == Stage.COMPLETE and s.loop_count == 1
    assert c.order[:5] == ["vision", "analysis", "knowledge", "bo", "guardian"]
    assert s.current_experiment_spec == real and not s.run_metadata.get("next_design_request")
    assert s.run_metadata["next_design_preview"]["print_scheduled"] is False


def test_initial_design_is_owned_by_bo_and_checks_estimated_mesh_size(tmp_path):
    c, identity = finish(tmp_path)
    s = c._state
    advise(s)
    before = s.model_dump()
    proposal = nd.plan(s, identity)
    assert s.model_dump() == before
    assert proposal["source"]["csv_sha256"] == identity["csv_sha256"]
    assert proposal["sampler"] == "latin_hypercube" and not proposal["used_as_training_point"]
    assert 5 <= proposal["cell_size_mm"] <= 10 and 0.6 <= proposal["wall_thickness_mm"] <= 1.2
    assert proposal["mesh_plan"]["inspection"] != "over_limit"
    assert len(proposal["excluded"]) == proposal["index"] - 1
    for skipped in proposal["excluded"]:
        assert skipped["estimated_triangles"] > proposal["mesh_plan"]["limit"]

    s.run_metadata["bo_agent"]["decision"]["design_only"]["source"]["specimen_id"] = "foreign"
    with pytest.raises(ValueError):
        nd.plan(s, identity)


def test_device_calls_are_never_available_to_the_final_design():
    class Original:
        def call(self, name, payload):
            assert name == "geometry.generate_metamaterial_stl"
            return payload

    tools = nd.GeometryTools(Original(), lambda: True)
    assert tools.list_tools() == ["geometry.generate_metamaterial_stl"]
    for name in (
        "printer.prepare",
        "equipment.pyautogui.run",
        "experiment.benchmark",
        "vision.utm_runtime.start",
    ):
        with pytest.raises(ValueError):
            tools.call(name, {})
    assert not tools.resource("serial.existing_owner")
    assert tools.call(tools.tool, {"id": 3}) == {"id": 3}
    tools.current = lambda: False
    with pytest.raises(ValueError):
        tools.call(tools.tool, {})


def request_after_manual_measurement(tmp_path, run_id, *, seed=None, legacy=False, raw="a"):
    """Exercise the real BO owner for an independently loaded specimen."""
    from agents.bo.agent import BOAgent
    from agents.bo.design_only import design_only_request

    ctrl, _ = finish(tmp_path)
    state = ctrl._state.model_copy(deep=True, update={"run_id": run_id, "loop_count": 0, "stage": Stage.BO})
    review = nd.review(context(), nd.Exploration(**RANGES, **({} if seed is None else {"seed": seed})))
    if legacy:
        review.pop("sampling", None)
    ctrl._state = state
    nd.bind(ctrl, state.run_metadata["orchestrator_planning_boundary"], review)
    observation = dict(run_id=run_id, experiment_id="experiment", specimen_id="part",
                       observation_id="measured", sha256=raw * 64, parameters={})
    return design_only_request(BOAgent(), state, observation)


def test_new_independent_series_explores_again_but_restored_run_replays_exactly(tmp_path):
    first = request_after_manual_measurement(tmp_path, "series-425")
    other = request_after_manual_measurement(tmp_path, "series-450")
    assert first == request_after_manual_measurement(tmp_path, "series-425")
    assert first["seed"] != other["seed"]
    assert first["geometry_request"] != other["geometry_request"]
    # Unknown internal geometry must not turn a changed force trace into training data.
    changed = request_after_manual_measurement(tmp_path, "series-425", raw="b")
    assert first["geometry_request"] == changed["geometry_request"]
    assert not any(item["used_as_training_point"] for item in (first, other, changed))


def test_explicit_and_legacy_exploration_seed_remain_reproducible(tmp_path):
    legacy = request_after_manual_measurement(tmp_path, "archived", legacy=True)
    pinned = request_after_manual_measurement(tmp_path, "fresh", seed=7)
    assert legacy["seed"] == pinned["seed"] == 7
    assert legacy["geometry_request"] == pinned["geometry_request"]
    assert legacy["excluded"][0]["estimated_triangles"] > legacy["mesh_plan"]["limit"]
    assert request_after_manual_measurement(tmp_path, "fresh", seed=0)["seed"] == 0


@pytest.mark.parametrize("seed", [True, -1, 1.5, 2**32])
def test_bad_independent_seed_is_rejected(seed):
    with pytest.raises(ValueError):
        nd.Exploration(**RANGES, seed=seed)

def test_completed_preview_rejects_a_substituted_seed(tmp_path):
    ctrl, identity = finish(tmp_path)
    advise(ctrl._state)
    ctrl._state.run_metadata["bo_agent"]["decision"]["design_only"]["seed"] ^= 1
    with pytest.raises(ValueError, match="BO advice"):
        nd.plan(ctrl._state, identity)
