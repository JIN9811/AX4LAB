"""Real planning store and workcell review with an offline model/transport."""

import json
from copy import deepcopy
from types import SimpleNamespace
import pytest

from app.planning_dialogue import dialogue_for
from tests.integration.test_orchestrator_setup_loop import actual_controller as actual_controller
from tests.unit.test_paired_pickup import offer, pair as pair
from tests.unit.test_support_free_pickup import workcell_controller
from orchestrator.state import Mode
from app import workcell_review as wc

MESSAGE = (
    "현재 실험 경로로 압축시험 계획을 잡아줘. 목표는 에너지 흡수 최대화, 재료 PLA, Gyroid 시편 "
    "50×50×50 mm, 셀 크기 범위 8~12 mm, 벽 두께 범위 0.8~1.2 mm. "
    "시편 총 8개 중 초기 LHS 4개, 나머지는 BO로 탐색하고 두 프린터에 병렬로 출력할 거야."
    " UTM 압축 속도 50 mm/min, 하중 범위 2,000 kgf, 종료 변위 35 mm."
)


async def test_schedule_survives_real_review_and_cannot_be_silently_changed(
    actual_controller, pair, monkeypatch
):
    c, guard = actual_controller
    c._state.mode = Mode.LIVE
    d = dialogue_for(c)
    packets = []

    async def model(*, prompt):
        packet = json.loads(prompt)
        packets.append(packet)
        values = (
            []
            if len(packets) > 1
            else [
                dict(field=k, value=v, source_quote=q)
                for k, v, q in [
                    ("goal", "에너지 흡수 최대화", "에너지 흡수 최대화"),
                    ("material", "PLA", "PLA"),
                    ("geometry_type", "gyroid", "Gyroid"),
                    ("specimen_size_mm", [50.0] * 3, "50×50×50 mm"),
                    ("cell_size_bounds_mm", [8, 12], "8~12 mm"),
                    ("wall_thickness_bounds_mm", [0.8, 1.2], "0.8~1.2 mm"),
                ]
            ]
        )
        return SimpleNamespace(
            model="fixture",
            raw={},
            text=json.dumps(
                dict(language="ko", action="review", updates=values, answer="계획을 확인해 주세요.")
            ),
        ), "ok"

    monkeypatch.setattr(c, "_complete_live_planning_prompt", model)
    reply = await d.turn(MESSAGE, intent="plan_active_workflow")
    assert reply["ok"], getattr(d, "last_error", reply.get("message"))
    packet = packets[0]
    assert len(json.dumps(packet, ensure_ascii=False).encode()) < 50000
    assert "simple_cubic" in packet["input_contract"]["geometry_type"]["enum"]
    assert {
        v["geometry_id"] for v in packet["input_contract"]["geometry_parameters"]["variants"]
    } == {"gyroid"}
    stored = deepcopy(d.pending)
    request = stored["request"]
    assert request["review"]["requested_schedule"] == {"specimens": 8, "parallel_printers": 2}
    assert request["agreed_inputs"]["initial_design_size"] == 4
    _, display, _ = offer(pair)
    owner, _ = workcell_controller(pair, monkeypatch, route=display["routes"][1])
    owner._planning_pending_request = lambda: deepcopy(d.pending)
    view = await wc.preview(owner, d.pending["pending_id"])
    assert view["requested_schedule"] == request["review"]["requested_schedule"]
    desired = dict(speed_mm_min=50.0, load_range_kgf=2000, end_displacement_mm=35.0)
    assert request["review"]["requested_trial"] == view["requested_trial"] == desired
    assert not d.values().get("qm100t_trial")
    cmd = wc.Confirmation(
        pending_id=d.pending["pending_id"],
        revision=view["revision"],
        confirmed=True,
        specimens=8,
        parallel_printers=2,
        transfer_fit_confirmed=True,
        first_station="printer_right",
        removal_confirmed=True,
        empty_pan_confirmed=True,
        support_free_pickup_confirmed=True,
        paired_pickup_confirmed=True,
        parameters=wc.Parameters(speed_mm_min=50.0, load_range_kgf=2000, end_displacement_mm=35.0),
    )
    with pytest.raises(ValueError, match="reviewed"):
        await wc.confirm(owner, cmd.model_copy(update=dict(specimens=1, parallel_printers=1)))
    with pytest.raises(ValueError, match="trial"):
        await wc.confirm(
            owner,
            cmd.model_copy(
                update={"parameters": cmd.parameters.model_copy(update={"speed_mm_min": 40})}
            ),
        )
    assert (await wc.confirm(owner, cmd))["reviewed"]
    approved = await wc.for_execution(owner, d.pending, d.values())
    assert approved["schedule"]["limit"] == 8 and approved["schedule"]["width"] == 2
    accepted = approved["qm100t_trial"]
    assert accepted["confirmed"] and dict(accepted["parameters"]) == dict(
        desired, x_mm=50.0, y_mm=50.0, z_mm=50.0
    )
    for key in ("speed_mm_min", "end_displacement_mm", "load_range_kgf"):
        tampered = deepcopy(approved)
        tampered["qm100t_trial"]["parameters"][key] += 1
        with pytest.raises(ValueError, match="trial"):
            c._reviewed_run_inputs(d.values(), tampered)
    assert (
        await d.turn(
            "시편 총 6개, 초기 LHS 3개로 조정해. UTM 속도만 30 mm/min으로.", intent="change_setup"
        )
    )["ok"]
    assert d.pending["request"]["review"]["requested_trial"] == dict(desired, speed_mm_min=30.0)
    assert d.pending["request"]["review"]["requested_schedule"] == dict(
        specimens=6, parallel_printers=2
    )
    assert d.pending["pending_id"] != stored["pending_id"]
    with pytest.raises(ValueError):
        await wc.for_execution(owner, d.pending, d.values())

    previous_id = d.pending["pending_id"]
    response = dict(
        action="review",
        language="ko",
        answer="시험 속도 변경안입니다.",
        updates=[dict(field="requested_trial.speed_mm_min", value=25.0, source_quote="25 mm/min")],
    )

    async def echo(*, prompt):
        return SimpleNamespace(model="fixture", raw={}, text=json.dumps(response)), "ok"

    monkeypatch.setattr(c, "_complete_live_planning_prompt", echo)
    change = "시험 속도만 25 mm/min으로 변경해 줘."
    assert (await d.turn(change, intent="change_setup"))["ok"], getattr(d, "last_error", "")
    assert d.pending["pending_id"] != previous_id
    assert d.pending["request"]["review"]["requested_trial"] == dict(desired, speed_mm_min=25)
    assert d.pending["request"]["review"]["requested_schedule"] == dict(
        specimens=6, parallel_printers=2
    )
    before = deepcopy(d.pending)
    response["updates"][0]["value"] = 75
    assert not (await d.turn(change, intent="change_setup"))["ok"]
    assert d.pending == before and not guard.physical_call_count


async def test_invalid_sampling_is_explained_without_changing_the_previous_plan(
    actual_controller, monkeypatch
):
    c, guard = actual_controller
    d = dialogue_for(c)
    first = dict(
        geometry_type="simple_cubic",
        geometry_parameters=dict(cell_size_mm=10, strut_diameter_mm=1.5),
    )
    second = dict(
        geometry_type="schwarz_p", geometry_parameters=dict(cell_size_mm=10, wall_thickness_mm=0.8)
    )
    phrase = "50×50×50 mm, simple_cubic 10/1.5, schwarz_p 10/0.8"

    async def model(*, prompt):
        values = [
            dict(field=k, value=v, source_quote=phrase)
            for k, v in (("specimen_size_mm", [50] * 3), ("specimen_series", [first, second]))
        ]
        return SimpleNamespace(
            model="fixture",
            raw={},
            text=json.dumps(
                dict(language="ko", action="collect", answer="목표는요?", updates=values)
            ),
        ), "ok"

    monkeypatch.setattr(c, "_complete_live_planning_prompt", model)
    r = await d.turn(phrase, intent="plan_active_workflow")
    assert not r["ok"]
    assert all(t in r["message"] for t in ("schwarz_p", "0.8", "251", "160"))
    assert not d.values() and not d.pending and not guard.physical_call_count


async def test_long_series_has_one_compact_readback_and_an_immutable_full_review(
    actual_controller, monkeypatch
):
    c, guard = actual_controller
    c._state.mode = Mode.LIVE
    d = dialogue_for(c)
    packets = []
    first = dict(
        geometry_type="simple_cubic",
        geometry_parameters=dict(cell_size_mm=10, strut_diameter_mm=1.5),
    )
    second = dict(
        geometry_type="schwarz_p", geometry_parameters=dict(cell_size_mm=12, wall_thickness_mm=1.6)
    )
    phrase = "PLA 시편 총 100개, 50×50×50 mm, simple_cubic 10/1.5, schwarz_p 12/1.6 순서로 50회 반복. 에너지 비교."

    async def model(*, prompt):
        packets.append(json.loads(prompt))
        values = [
            dict(field=k, value=v, source_quote=phrase)
            for k, v in (
                ("goal", "에너지 비교"),
                ("material", "PLA"),
                ("specimen_size_mm", [50] * 3),
                ("specimen_series", [first, second] * 50),
            )
        ]
        if len(packets) > 1:
            values = []
        return SimpleNamespace(
            model="fixture",
            raw={},
            text=json.dumps(
                dict(
                    language="ko",
                    action="review" if values else "answer",
                    answer="계획을 확인해 주세요.",
                    updates=values,
                )
            ),
        ), "ok"

    monkeypatch.setattr(c, "_complete_live_planning_prompt", model)
    r = await d.turn(phrase, intent="plan_active_workflow")
    assert r["ok"], d.last_error["reason"]
    before = deepcopy(d.pending)
    assert len(before["request"]["review"]["specimen_series"]["items"]) == 100
    reply = await d.turn("100번째 시편은 무슨 형상이야?", intent="question")
    assert reply["ok"]
    assert (
        "100" in reply["message"]
        and "Schwarz P" in reply["message"]
        and "1.6 mm" in reply["message"]
    )
    assert "Simple cubic" not in reply["message"]
    assert not guard.physical_call_count and d.pending == before
    size = len(json.dumps(packets[-1], ensure_ascii=False).encode())
    assert size < 50000, {k: len(json.dumps(v)) for k, v in packets[-1].items()}
    series = packets[-1]["agreed_inputs"]["specimen_series"]
    assert series["count"] == len(series["order"]) == 100
    assert series["designs"][series["order"][99]]["geometry_id"] == "schwarz_p"
    assert series["designs"][series["order"][0]]["resolution"] == 135
    assert (await d.turn("시편 총 30개로 변경해줘", intent="change_setup"))["ok"]
    assert d.pending == before and d.values()["specimen_count"] == 100
