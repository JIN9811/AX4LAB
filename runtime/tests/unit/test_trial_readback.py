import pytest

VALUES = {"speed_mm_min": 25.0, "end_displacement_mm": 35, "load_range_kgf": 2000}
MESSAGE = "시험 속도만 25 mm/min으로 변경해 줘."


@pytest.mark.parametrize(
    "name,value,quote",
    [
        ("requested_trial.speed_mm_min", 25.0, "25 mm/min"),
        ("requested_trial", dict(speed_mm_min=25), MESSAGE),
    ],
)
def test_echo_can_only_repeat_an_explicit_requested_value(name, value, quote):
    from app.planning_trial import spoken, filter_matching_echoes

    other = dict(field="goal", value="evaluate", source_quote="evaluate")
    echo = dict(field=name, value=value, source_quote=quote)
    assert filter_matching_echoes([other, echo], MESSAGE, spoken(MESSAGE)) == [other]


@pytest.mark.parametrize(
    "name,value,quote",
    [
        ("requested_trial.speed_mm_min", 25, "25"),
        ("requested_trial.speed_mm_min", 25, "25 mm/s"),
        ("requested_trial.speed_mm_min", 20, "25 mm/min"),
        ("requested_trial.speed_mm_min", True, "25 mm/min"),
        ("requested_trial.speed_mm_min", 25, None),
        ("requested_trial.load_range_kgf", 2000, MESSAGE),
        ("requested_trial", dict(speed_mm_min=25, confirmed=True), MESSAGE),
        ("requested_trial", dict(speed_mm_min=25, load_range_kgf=2000), MESSAGE),
        ("requested_trial", 25, MESSAGE),
        ("requested_trial.__class__", 25, MESSAGE),
    ],
)
def test_unquoted_units_extra_parameters_and_authority_are_rejected(name, value, quote):
    from app.planning_trial import spoken, filter_matching_echoes, TrialReview

    with pytest.raises(TrialReview):
        filter_matching_echoes(
            [dict(field=name, value=value, source_quote=quote)], MESSAGE, spoken(MESSAGE)
        )


def test_trial_readback_matches_pending_review_and_distinguishes_unset_values():
    from app.planning_trial import readback

    view = {"purpose": "run_review", "request": {"review": {"requested_trial": dict(VALUES)}}}
    q = "지금 계획한 압축시험 속도와 종료 변위, 하중 범위를 알려줘."
    answer = readback(q, view)
    assert (
        "25 mm/min" in answer and "35 mm" in answer and "2,000 kgf" in answer and "검토" in answer
    )
    assert readback("What is the proposed test speed?", view).startswith("Proposed")
    assert not readback("어제 실제 시험 속도는 얼마였어?", view)
    assert not readback("지금 하중 범위가 2000 kgf인 이유는 뭐야?", view)
    assert not readback("시험 속도를 40으로 변경해", view)
    assert not readback("현재 종료 조건을 추천해 줘", view)
    assert not readback("최대 하중은 얼마야?", view)
    assert not readback("Why this speed?", view)
    assert not readback("기존 시험 속도를 알려줘", None)
    del view["request"]["review"]["requested_trial"]["end_displacement_mm"]
    text = readback(q, view)
    assert "미지정" in text and "35 mm" not in text
