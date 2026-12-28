"""Operator-authored counts must reach the same approved workcell schedule."""

from copy import deepcopy
import pytest

from app.planning_dialogue import ResearchDialogue
from app.planning_research_review import reviewed_constraints
from app.workcell_review import schedule
from tests.unit.test_catalog_series import configured, series
from orchestrator.state import Mode


def dialogue(tmp_path):
    c = configured(tmp_path)
    c._state.mode = Mode.LIVE
    d = ResearchDialogue(c)
    d.values = lambda: {}
    return d


def row(key, value, quote):
    return {"field": key, "value": value, "source_quote": quote}


@pytest.mark.parametrize(
    ("message", "count", "lhs", "width"),
    [
        ("시편 총 8개 중 초기 LHS 4개, 두 프린터에 병렬로 출력해", 8, 4, 2),
        ("Make 9 specimens with 3 initial LHS points using 2 printers in parallel", 9, 3, 2),
        ("LHS 4개 이후 BO 3개를 프린터 한 대로", 7, 4, 1),
        ("LHS 4 + BO 6, 2대 병렬", 10, 4, 2),
        ("LHS 4 + BO 6 2대 병렬", 10, 4, 2),
        ("LHS 4 + BO 6. 프린터 2대", 10, 4, 2),
        ("4개 LHS 6개 BO, 두 대 병렬", 10, 4, 2),
        ("초기 LHS 4개, BO 6개 두 대로 병렬", 10, 4, 2),
        ("4 LHS, 6 BO with both printers", 10, 4, 2),
    ],
)
def test_message_pins_only_the_requested_schedule(tmp_path, message, count, lhs, width):
    d = dialogue(tmp_path)
    updates = d._updates([], message, "change_setup")
    assert updates == dict(specimen_count=count, initial_design_size=lhs, parallel_printers=width)
    assert d._updates([], message + " 가능해?", "question") == {}
    fields = d.fields()
    assert all(fields[key]["type"] == "int" for key in updates)


@pytest.mark.parametrize(
    ("message", "key", "value", "quote"),
    [
        ("시편 50 mm", "specimen_count", 50, "50"),
        ("시편 총 8개, LHS 4개", "specimen_count", 4, "4개"),
        ("시편 총 8개, LHS 4개", "initial_design_size", 8, "8개"),
        ("425번 450번에 시편 2개", "parallel_printers", 2, "2개"),
        ("시편 3개", "specimen_count", True, "3개"),
        ("시편 1000개", "specimen_count", 1000, "1000개"),
        ("프린터 3대", "parallel_printers", 3, "3대"),
    ],
)
def test_model_cannot_substitute_equipment_dimensions_or_counts(
    tmp_path, message, key, value, quote
):
    with pytest.raises(ValueError):
        dialogue(tmp_path)._updates([row(key, value, quote)], message, "change_setup")


def test_implicit_numbers_do_not_set_a_budget_or_claim_both_printers(tmp_path):
    d = dialogue(tmp_path)
    for text in (
        "425,450번 50×50×50 mm",
        "성능 2배 개선, 3D 프린팅",
        "35 mm 종료, 2,000 kgf",
        "1층만 출력",
        "지난 실험은 9개였어",
    ):
        assert d._updates([], text, "change_setup") == {}
    assert d._updates([], "시편 총 4개로 변경", "change_setup") == dict(specimen_count=4)
    with pytest.raises(ValueError):
        d._updates([], "시편 1개를 프린터 2대로 동시에", "change_setup")


def test_browser_history_and_unreviewed_overrides_cannot_change_the_count():
    clean = reviewed_constraints(
        dict(specimen_count=90, parallel_printers=2), dict(goal="compare", material="PLA"), {}
    )
    assert "specimen_count" not in clean and "parallel_printers" not in clean


def workcell():
    return dict(
        cas_scale=dict(port="offline"),
        removal={"task_id": "remove"},
        routes=[dict(station="A", printer="425"), dict(station="B", printer="450")],
        requested_schedule=dict(specimens=7, parallel_printers=2),
    )


def test_job_queue_matches_the_approved_counts():
    view = workcell()
    plan = schedule(view, 7, 2, True)
    assert (plan["limit"], plan["width"]) == (7, 2)
    for count, width in [(8, 2), (7, 1), (1, 1)]:
        with pytest.raises(ValueError, match="reviewed"):
            schedule(view, count, width, True)


def test_mismatched_live_inputs_are_blocked_before_design(tmp_path):
    c = dialogue(tmp_path).controller
    params = dict(specimen_count=7, parallel_printers=2, material="PLA")
    with pytest.raises(ValueError, match="reviewed"):
        c._reviewed_run_inputs(params, dict(schedule=dict(limit=6, width=2)))
    with pytest.raises(ValueError, match="reviewed"):
        c._reviewed_run_inputs(params, {})
    assert not c._state.run_metadata.get("planning_cycle_contract")


def test_fixed_series_requires_the_same_count_if_spoken(tmp_path):
    d = dialogue(tmp_path)
    d.values = lambda: deepcopy(series())
    with pytest.raises(ValueError):
        d._updates([], "시편 총 5개", "change_setup")


@pytest.mark.parametrize(
    ("message", "applied"),
    [
        ("현재 실험 경로로 압축시험 계획을 잡아줘. 시편 총 8개 중 초기 LHS 4개", True),
        ("우리 AX4LAB 경로 그대로 실험계획을 잡자", True),
        ("Plan on the current experimental workflow, 4 initial LHS points.", True),
        ("기존 실험 경로를 수정해서 계획해", False),
        ("현재 실험 경로를 새로 설계하는 계획", False),
        ("현재 실험 결과를 가지고 다른 계획을 만들어", False),
        ("Make a plan to rewire the current experiment graph.", False),
    ],
)
def test_intake_keeps_an_explicit_applied_workflow_out_of_graph_authoring(message, applied):
    from agents.core.orchestrator.decision import _uses_active_workflow

    assert _uses_active_workflow(message, None) is applied


def test_separate_phase_numbers_before_the_sampler_and_change_only_new_totals(tmp_path):
    d = dialogue(tmp_path)
    assert d._updates([], "시편 6개 중 4개는 LHS, 나머지 BO", "change_setup") == dict(
        specimen_count=6, initial_design_size=4
    )
    assert d._updates([], "총 8개 LHS 4개", "change_setup") == dict(
        specimen_count=8, initial_design_size=4
    )
    assert d._updates(
        [], "기존 실험은 8개였고 이번에는 시편 총 6개로 계획해", "change_setup"
    ) == dict(specimen_count=6)


def test_model_menu_retains_all_supported_names_and_details_for_selected_shapes_only(tmp_path):
    import json
    from app.planning_context import relevant_fields

    fields = dialogue(tmp_path).fields()
    original = deepcopy(fields)
    inputs = {
        "specimen_series": [
            {"geometry_type": "voronoi"},
            {"geometry_request": {"geometry_id": "octet"}},
        ]
    }
    result = relevant_fields(fields, "다음 시편은 단순 입방, 그리고 Schwarz-P를 만들어줘", inputs)
    assert {v["geometry_id"] for v in result["geometry_parameters"]["variants"]} == {
        "simple_cubic",
        "schwarz_p",
        "voronoi",
        "octet",
    }
    assert fields == original
    fields["design_profile_id"]["profiles"] = [
        dict(id=f"test_{i:04d}", name="p" * 45 + str(i), revision=i) for i in range(500)
    ]
    text = " and ".join(fields["geometry_type"]["enum"]) + " test_0500 test_0055"
    result = relevant_fields(fields, text, {})
    assert result["geometry_type"] == original["geometry_type"]
    assert len(json.dumps(result).encode()) < 30000
    assert [v["id"] for v in result["design_profile_id"]["profiles"]] == ["test_0055"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "기존 실험 경로로 전체 시편 9개, 초기 LHS 3개로 해 줘.",
            dict(specimen_count=9, initial_design_size=3),
        ),
        (
            "Plan 4 initial LHS points followed by 3 BO points with both printers",
            dict(specimen_count=7, initial_design_size=4, parallel_printers=2),
        ),
        (
            "시편 총 8개, LHS 4개, 425번이랑 450번을 써",
            dict(specimen_count=8, initial_design_size=4),
        ),
        ("시편 1.5개", {}),
        ("시편은 5개로 하지 말고 3개로", {}),
        ("3D printer, samples are 50 mm. Target a 2x improvement.", {}),
    ],
)
def test_only_requested_phase_quantities_count(text, expected):
    from app.planning_schedule import quantities

    assert quantities(text) == expected


def test_unset_catalog_sampling_uses_minimum_for_the_same_design_without_altering_profile(tmp_path):
    from workspaces.design.series import pin
    from workspaces.design.agent_inputs import resolve_agent_inputs

    shape = dict(
        geometry_type="simple_cubic",
        geometry_parameters=dict(cell_size_mm=10, strut_diameter_mm=1.5),
    )
    fixed = dict(
        geometry_type="schwarz_p",
        representation="sheet",
        geometry_parameters=dict(cell_size_mm=12, wall_thickness_mm=1.6),
    )
    values = dict(specimen_size_mm=[50] * 3, material="PLA", specimen_series=[shape, fixed])
    before = deepcopy(values)
    accepted = pin(values, tmp_path)
    assert values == before and accepted == pin(accepted, tmp_path)
    first, second = [x["geometry_request"] for x in accepted["specimen_series"]]
    assert first["resolution"] == 135 and first["parameters"]["strut_diameter_mm"] == 1.5
    assert second["resolution"] == 128 and second["parameters"]["wall_thickness_mm"] == 1.6
    with pytest.raises(ValueError, match="minimum resolution 135"):
        resolve_agent_inputs(dict(shape, specimen_size_mm=[50] * 3, resolution=128))
    fixed["geometry_parameters"]["wall_thickness_mm"] = 0.8
    with pytest.raises(ValueError, match="required resolution 251 exceeds 160"):
        pin(values, tmp_path)


@pytest.mark.parametrize(
    ("request_text", "expected"),
    [
        ("확정 전이야. 시편 순서와 두께를 알려 줘.", "planning_question"),
        ("지금 검토 중인 시편은 총 몇 개야?", "planning_question"),
        ("What is the current specimen order and printer count?", "planning_question"),
        ("순서를 바꿔서 별도 실험을 설계해줘", "infer_experiment_route"),
        ("새로운 실험 경로를 설계해줘", "infer_experiment_route"),
        ("지난 실험의 두께와 하중을 알려 줘", "infer_experiment_route"),
    ],
)
async def test_pending_plan_question_does_not_replace_the_graph_or_decision(request_text, expected):
    from agents.core.orchestrator.decision import classify_chat_request
    from tests.unit.test_orchestrator_decision import Model, state

    series = [
        dict(geometry_request=dict(geometry_id="simple_cubic", parameters={"value": "long" * 131}))
    ] * 100
    pending = dict(
        purpose="provide_inputs",
        kind="conversation",
        pending_id="p1",
        request={"agreed_inputs": {"specimen_series": series}},
    )
    model = Model(dict(intent="infer_experiment_route", reason="route", pending_id=None))
    ctx = dict(route_design=True, planning_questions=True, request=dict(pending_request=pending))
    result = await classify_chat_request(
        state(), model, message=request_text, pending_id="p1", context=ctx
    )
    assert result["intent"] == expected
    assert result["pending_id"] is None
    assert len(str(model.prompts[0][0]["context"])) < 10000
    assert len(pending["request"]["agreed_inputs"]["specimen_series"]) == 100


@pytest.mark.parametrize(
    ("message", "values"),
    [
        (
            "압축 50mm/min, 2,000 kgf 범위, 35 mm 종료",
            dict(speed_mm_min=50.0, load_range_kgf=2000, end_displacement_mm=35.0),
        ),
        (
            "UTM crosshead speed 10.25 mm/min, end displacement 12.5 mm, load range 5000 kgf",
            dict(speed_mm_min=10.25, load_range_kgf=5000, end_displacement_mm=12.5),
        ),
        ("시편 50×50×50 mm, 5000 kgf에서 파손", {}),
        ("압축시험 지난번에 하중 범위 5000 kgf였어", {}),
        ("시험체 PLA, 출력 속도 80 mm/min, 예상 종료 8분", {}),
        ("UTM 속도 50 mm/s", {}),
        ("출력 종료 35 mm", {}),
        ("압축 속도 10~50 mm/min", {}),
    ],
)
def test_trial_collects_only_labelled_units_without_instrument_authority(message, values):
    from app.planning_trial import spoken, requested

    assert spoken(message) == values
    for value in (
        {"confirmed": True},
        {"load_range_kgf": 2001},
        {"speed_mm_min": -10},
        {"end_displacement_mm": 51},
    ):
        with pytest.raises(ValueError):
            requested({"requested_trial": value, "specimen_size_mm": [50] * 3})


def test_readback_separates_strut_and_wall_from_outer_size():
    from app.planning_context import series_readback

    items = [
        dict(
            ordinal=1,
            geometry_id="simple_cubic",
            representation="strut",
            parameters=dict(cell_size_mm=10.0, strut_diameter_mm=1.5),
        ),
        dict(
            ordinal=2,
            geometry_id="schwarz_p",
            representation="sheet",
            parameters=dict(cell_size_mm=12.0, wall_thickness_mm=1.6),
        ),
    ]
    pending = dict(
        purpose="run_review",
        kind="conversation",
        request=dict(
            agreed_inputs=dict(specimen_size_mm=[50] * 3),
            review=dict(specimen_series={"items": items}),
        ),
    )
    text = series_readback("확정 전이야. 시편 순서와 두께를 알려 줘.", pending, "ko")
    for word in (
        "Simple cubic",
        "Schwarz P",
        "기둥 지름 1.5 mm",
        "벽 두께 1.6 mm",
        "셀 12 mm",
        "50 × 50 × 50 mm",
    ):
        assert word in text
    assert "두께 50" not in text
    en = series_readback("What is the thickness of specimen 2?", pending, "en")
    assert "wall thickness 1.6 mm" in en and "Simple cubic" not in en
    for message in (
        "이전 시편의 두께는?",
        "What is the best cell size?",
        "왜 이 두께를 선택했어?",
        "어떻게 만들지?",
        "병렬 출력 시간은 얼마야?",
    ):
        assert not series_readback(message, pending, "ko")


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("시편 2번을 425에서 출력해", {}),
        ("시편 3종, 총 9개 중 LHS 4개", dict(specimen_count=9, initial_design_size=4)),
        ("시편 3개씩 두 프린터", dict(parallel_printers=2)),
        ("시편 2개에서 6개로 늘려", dict(specimen_count=6)),
        ("1번 시편은 LHS 4개 중 하나", dict(initial_design_size=4)),
        ("검증 후 전체 1사이클", dict(specimen_count=1)),
        ("LHS 4개 + BO 2개", dict(specimen_count=6, initial_design_size=4)),
        (
            "시편 총 4개, 2대의 프린터에서 출력하고 UTM 2,000 kgf 범위로",
            dict(specimen_count=4, parallel_printers=2),
        ),
        ("압축시험은 425번 프린터 시편 1개", dict(specimen_count=1)),
    ],
)
def test_counts_are_not_ordinals_categories_or_quantities_per_group(message, expected):
    from app.planning_schedule import quantities

    assert quantities(message) == expected


def test_named_phases_do_not_double_count_or_silently_override_total():
    from app.planning_schedule import quantities, virtual_test_schedule

    assert quantities("총 10개 중 LHS 4개 BO로 나머지") == dict(specimen_count=10, initial_design_size=4)
    assert quantities("LHS 4개 BO로 최적화") == dict(initial_design_size=4)
    assert quantities("LHS 4 + BO 6으로 진행") == dict(initial_design_size=4, specimen_count=10)
    assert quantities("LHS 4 + BO 6.5 mm") == dict(initial_design_size=4)
    with pytest.raises(ValueError, match="conflicting"):
        quantities("시편 총 8개, LHS 4개, BO 6개")
    assert not virtual_test_schedule("테스트 모드, 가상 브릿지, LHS 4 + BO 6")
