"""The queue consumes the reviewed order, even when the shapes are different."""

from copy import deepcopy

import pytest

from app import workcell_review
from app.planning_dialogue import missing_inputs
from tests.unit.test_specimen_queue import owner, plan


def series():
    lattice = dict(
        geometry_type="simple_cubic",
        geometry_parameters=dict(cell_size_mm=10.0, strut_diameter_mm=1.6),
        resolution=144,
    )
    sheet = dict(
        geometry_type="schwarz_p",
        geometry_parameters=dict(cell_size_mm=10.0, wall_thickness_mm=1.4),
        resolution=144,
    )
    return dict(
        specimen_size_mm=[50.0, 50.0, 50.0],
        material="PLA",
        specimen_series=[lattice, sheet, deepcopy(lattice)],
    )


def configured(tmp_path):
    c = owner(tmp_path)
    c._validated_printer_defaults = lambda **kw: dict(
        top_cap_enabled=True, bottom_cap_enabled=True, skin_thickness_mm=0.8
    )
    return c


def prepared(c, values):
    result = c._planning_start_readiness(
        goal="Compare energy absorption in compression", constraints=values, include_history=False
    )
    assert not result["missing"]
    return result["constraints"]


def test_prepare_uses_descriptors_not_the_default_gyroid_or_printer_caps(tmp_path):
    c = configured(tmp_path)
    values = series()
    assert missing_inputs(dict(goal="Compare energy absorption in compression", **values)) == []
    effective = prepared(c, values)
    assert len(effective["specimen_series_sha256"]) == 64
    assert "top_cap_enabled" not in effective
    assert "geometry_type" not in effective
    assert "geometry_request" not in effective
    assert effective == prepared(c, effective)
    values["specimen_series"].reverse()
    values["specimen_series"][1]["geometry_parameters"]["wall_thickness_mm"] = 1.5
    assert effective["specimen_series_sha256"] != prepared(c, values)["specimen_series_sha256"]


def test_design_receives_one_locked_request_for_each_reviewed_ordinal(tmp_path):
    c = configured(tmp_path)
    inputs = prepared(c, series())
    base = deepcopy(inputs)
    c._state.run_metadata["bo_recommended_constraints"] = {"cell_size_mm": 6.8, "wall_thickness_mm": 0.8}
    for n, f in enumerate(["simple_cubic", "schwarz_p", "simple_cubic"], 1):
        c._state.loop_count = n - 1
        answer = c._publish_orchestrator_design_contract(inputs, cycle_index=n, total_cycles=3)
        contract = c._state.run_metadata["orchestrator_design_contract"]
        assert contract["phase"] == "catalog_request" and contract["geometry_request"]["geometry_id"] == f
        assert contract["geometry_request"]["parameters"]["cell_size_mm"] == 10.0
        assert contract["specimen_series_sha256"] == inputs["specimen_series_sha256"]
        assert contract["cycle_index"] == n and not contract.get("geometry_candidates")
        assert not any(k in answer for k in ("wall_thickness_mm", "cell_size_mm", "specimen_series"))
        assert "specimen_series" not in contract["manufacturing_constraints"]
    assert inputs == base


@pytest.mark.parametrize(
    "bad",
    [
        "single",
        "empty",
        "nested",
        "transport",
        "approved",
        "existing",
        "size",
        "profile",
        "bounds",
        "optimization",
        "candidate",
        "geometry",
        "unknown",
        "materials",
        "too_many",
        "invalid_type",
    ],
)
def test_reject_mixed_authority_or_ambiguous_series(tmp_path, bad):
    c = configured(tmp_path)
    value = series()
    first = value["specimen_series"][0]
    if bad == "single":
        value["specimen_series"] = [first]
    if bad == "empty":
        value["specimen_series"] = []
    if bad == "nested":
        first["constraints"] = {"print": {}}
    if bad == "transport":
        first["print"] = {"start_immediately": True}
    if bad == "approved":
        first["support_removal_verified"] = True
    if bad == "existing":
        value["existing_specimen"] = True
    if bad == "size":
        first["specimen_size_mm"] = [30] * 3
    if bad == "profile":
        first["design_profile_id"] = "missing"
    if bad == "bounds":
        value["cell_size_bounds_mm"] = [5, 10]
    if bad == "optimization":
        value["initial_design_size"] = 3
    if bad == "candidate":
        value["geometry_candidates"] = [first]
    if bad == "geometry":
        value["geometry_type"] = "gyroid"
    if bad == "unknown":
        first["geometry_type"] = "not-installed"
    if bad == "materials":
        first["material"] = "Nylon"
    if bad == "too_many":
        value["specimen_series"] = [first] * 101
    if bad == "invalid_type":
        value["specimen_series"] = ["gyroid", "schwarz_p"]
    with pytest.raises(ValueError):
        prepared(c, value)


@pytest.mark.parametrize("n,total", [(0, 3), (4, 3), (True, 3), (2, 4), (1, 2)])
def test_ordinal_and_size_come_from_the_reviewed_series(tmp_path, n, total):
    c = configured(tmp_path)
    with pytest.raises(ValueError):
        c._publish_orchestrator_design_contract(prepared(c, series()), cycle_index=n, total_cycles=total)


def test_admission_locks_the_user_count_and_plan_digest(tmp_path):
    from workspaces.design.series import preview

    c = configured(tmp_path)
    inputs = prepared(c, series())
    display = preview(inputs, c._paths.memory_root)
    assert [r["geometry_id"] for r in display["items"]] == ["simple_cubic", "schwarz_p", "simple_cubic"]
    view = dict(
        cas_scale={"connected": True},
        removal={"id": "arm"},
        routes=plan()["routes"],
        specimen_series=display,
    )
    schedule = workcell_review.schedule(view, 3, 2, True)
    assert schedule["specimen_series_sha256"] == inputs["specimen_series_sha256"]
    with pytest.raises(ValueError):
        workcell_review.schedule(view, 1, 1, True)
    with pytest.raises(ValueError):
        workcell_review.schedule(view, 4, 2, True)
    inputs["specimen_series"][1] = deepcopy(inputs["specimen_series"][0])
    with pytest.raises(ValueError):
        c._publish_orchestrator_design_contract(inputs, cycle_index=2, total_cycles=3)


def test_series_cannot_hide_an_invalid_later_design(tmp_path):
    values = series()
    values["specimen_series"][1]["geometry_parameters"]["wall_thickness_mm"] = 1.2
    with pytest.raises(ValueError, match="required resolution"):
        prepared(configured(tmp_path), values)


@pytest.mark.usefixtures("handoff_no_external")
async def test_chat_collects_mixed_series_and_reviews_exact_order_without_start(monkeypatch):
    from app.bootstrap import load_runtime
    from app.planning_dialogue import ResearchDialogue
    from tests.unit.test_planning_dialogue import response

    c = load_runtime()
    c._bind_planning_session(None)
    d = ResearchDialogue(c)
    goal = "Compare energy absorption in compression"
    order = "simple_cubic 1.6 mm, schwarz_p 1.4 mm, simple_cubic 1.6 mm"
    message = f"{goal} · PLA · 50×50×50 mm · cell 10 mm, resolution 144 · {order}"
    value = series()

    async def model(**kwargs):
        return response(
            "review",
            "시편 세 개의 조건과 순서를 검토해 주세요.",
            [
                {"field": key, "value": v, "source_quote": quote}
                for key, v, quote in [
                    ("goal", goal, goal),
                    ("material", "PLA", "PLA"),
                    ("specimen_size_mm", value["specimen_size_mm"], "50×50×50 mm"),
                    ("specimen_series", value["specimen_series"], order),
                ]
            ],
        ), "ok"

    monkeypatch.setattr(c, "_complete_live_planning_prompt", model)
    result = await d.turn(message, intent="confirm_pending")
    assert result["ok"], getattr(d, "last_error", result.get("message"))
    assert not c._planning_handoff_task
    review = d.pending["request"]["review"]["specimen_series"]
    assert len(review["sha256"]) == 64
    assert [item["geometry_id"] for item in review["items"]] == [
        "simple_cubic",
        "schwarz_p",
        "simple_cubic",
    ]
    assert [item["ordinal"] for item in review["items"]] == [1, 2, 3]


def test_slot_checks_design_and_provider_before_reserving_and_after_restore(tmp_path):
    import json
    from workspaces.design.series import preview
    from experiments.specimen_queue import Queue

    c = configured(tmp_path)
    inputs = prepared(c, series())
    display = preview(inputs, tmp_path)
    view = dict(
        cas_scale={"connected": True},
        removal={"id": "arm"},
        routes=plan()["routes"],
        specimen_series=display,
    )
    schedule = workcell_review.schedule(view, 3, 2, True)
    queue = Queue(tmp_path, c._state, schedule)
    route = schedule["routes"][0]

    def selected(n):
        meta = display["items"][n - 1]
        return dict(
            specimen_id=f"part-{n}",
            geometry_request=inputs["specimen_series"][n - 1]["geometry_request"],
            candidate_fingerprint=meta["request_sha256"],
            source_fingerprint=meta["source_fingerprint"],
        )

    with pytest.raises(ValueError, match="catalog"):
        queue.reserve(selected(2), route, {}, optimized=False)
    with pytest.raises(ValueError, match="catalog"):
        queue.reserve(dict(selected(1), source_fingerprint="f" * 64), route, {}, optimized=False)
    with pytest.raises(ValueError, match="catalog"):
        queue.reserve(
            dict(selected(1), geometry_request=selected(2)["geometry_request"]), route, {}, optimized=False
        )
    assert queue.rows() == []
    queue.reserve(selected(1), route, {}, optimized=False)
    assert Queue(tmp_path, c._state, schedule).rows()[0]["spec"]["specimen_id"] == "part-1"
    with queue.transaction() as connection:
        connection.execute(
            "UPDATE specimen_pipeline SET body=? WHERE series=?",
            (json.dumps(dict(spec=selected(2), route=route, design={})), queue.key),
        )
    with pytest.raises(ValueError, match="catalog"):
        Queue(tmp_path, c._state, schedule).rows()
