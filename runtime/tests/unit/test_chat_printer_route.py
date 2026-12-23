"""A named bed is a request for review, never an action or a source of cycle counts."""

from types import SimpleNamespace as NS

import pytest

from app.planning_research_review import reviewed_constraints
from tests.unit.test_chat_schedule import dialogue
from tests.unit.test_bambu_existing_specimen import fleet as fleet
from tests.unit.test_paired_pickup import pair as pair


def register(d, monkeypatch):
    from device_bridges.printer_fleet import dispatch

    profiles = {
        "p_a": NS(label="3DP-20P-425", profile_id="p_a", station="printer_left"),
        "p_b": NS(label="3DP-20P-450", profile_id="p_b", station="printer_right"),
    }
    for p in profiles.values():
        p.enabled, p.verified, p.read_only, p.revision = True, True, False, 7
    policy = {"active_profile_id": "p_b", "allowed_profile_ids": ["p_a", "p_b"], "policy": "auto"}
    manager = NS(config=NS(profiles=profiles, profile=profiles.__getitem__))
    monkeypatch.setattr(d.controller, "_bound_printer", lambda assignment: manager)
    monkeypatch.setattr(dispatch, "snapshot", lambda m: policy if m is manager else None)
    return profiles, policy


@pytest.mark.parametrize(
    "message,profile",
    [
        ("425번 프린터로 시편 총 8개 LHS 3개", "p_a"),
        ("프린터는 450번으로 시편 8개 LHS 3개", "p_b"),
        ("3DP-20P-425에서 시편 8개, LHS 3개", "p_a"),
        ("8 specimens on printer 450 with 3 LHS points", "p_b"),
    ],
)
def test_registered_printer_is_a_request_for_the_same_review(tmp_path, monkeypatch, message, profile):
    d = dialogue(tmp_path)
    profiles, _ = register(d, monkeypatch)
    updates = d._updates([], message, "plan_active_workflow")
    assert updates == {
        "specimen_count": 8,
        "initial_design_size": 3,
        "requested_printer": {
            "profile_id": profile,
            "station": profiles[profile].station,
            "label": profiles[profile].label,
            "revision": 7,
        },
    }
    assert d._updates([], message, "question") == {}
    assert "requested_printer" not in d.fields() and "printer_profile_id" not in d.fields()
    assert "printer_profile_id" not in updates


@pytest.mark.parametrize(
    "text",
    [
        "Bambu Lab X2D 사용",
        "425,450번 50×50×50 mm",
        "작업 450번",
        "시편 425번 로드",
        "425번째 시편",
        "지난 실험은 425번 프린터",
        "450번 프린터 말고",
        "시편 450번을 프린터에 넣어",
        "시험 425번 완료",
        "프린터 425번 사용 가능해?",
        "하중 범위 450 kgf",
        "프린터 2대 말고",
        "프린터 425 mm/s",
    ],
)
def test_no_printer_is_inferred_from_an_id_measurement_or_question(tmp_path, monkeypatch, text):
    d = dialogue(tmp_path)
    register(d, monkeypatch)
    assert "requested_printer" not in d._updates([], text, "change_setup")


@pytest.mark.parametrize("fault", ["inactive", "read_only", "disabled", "unverified", "ambiguous", "unknown"])
def test_unknown_or_unavailable_printer_cannot_fall_back_to_a_different_bed(tmp_path, monkeypatch, fault):
    d = dialogue(tmp_path)
    profiles, policy = register(d, monkeypatch)
    if fault == "inactive":
        policy.update(policy="fixed", allowed_profile_ids=["p_b"])
    if fault == "ambiguous":
        profiles["p_b"].label = "other-425"
    if fault in ("read_only", "disabled", "unverified"):
        setattr(
            profiles["p_a"],
            {"disabled": "enabled", "unverified": "verified"}.get(fault, fault),
            fault == "read_only",
        )
    with pytest.raises(ValueError, match="printer"):
        d._updates([], "프린터 999번" if fault == "unknown" else "425번 프린터로 출력해", "change_setup")


def test_single_printer_cannot_become_two_lanes_or_a_browser_pin(tmp_path, monkeypatch):
    d = dialogue(tmp_path)
    register(d, monkeypatch)
    with pytest.raises(ValueError, match="printer"):
        d._updates([], "425번 프린터로 시편 3개, 병렬 2대", "plan_active_workflow")
    supplied = d._updates([], "450번 미출력 하강", "plan_active_workflow", existing=True)
    assert supplied["requested_printer"]["station"] == "printer_right"
    cleaned = reviewed_constraints(
        {"requested_printer": supplied["requested_printer"]}, {"goal": "compress"}, {}
    )
    assert "requested_printer" not in cleaned
    admitted = reviewed_constraints(
        {}, {**supplied, "existing_specimen": True, "specimen_size_mm": [50] * 3}, {}
    )
    assert admitted["requested_printer"] == supplied["requested_printer"]
    assert "printer_profile_id" not in admitted


def test_reselect_restore_and_changed_printer(tmp_path, monkeypatch):
    from app import planning_printer

    d = dialogue(tmp_path)
    profiles, _ = register(d, monkeypatch)
    original = d._updates([], "프린터 425번으로", "change_setup")
    d.values = lambda: original
    latest = d._updates([], "450번으로", "change_setup")
    assert latest["requested_printer"]["profile_id"] == "p_b"
    assert d._updates([], "프린터 자동 배정", "change_setup") == {"requested_printer": {"policy": "auto"}}
    assert planning_printer.requested(d.controller, original)["label"] == "3DP-20P-425"
    profiles["p_a"].revision += 1
    with pytest.raises(ValueError, match="printer"):
        planning_printer.requested(d.controller, original)


@pytest.mark.parametrize("change", ["", "station", "settings", "alternate", "operator", "width", "identity"])
async def test_workcell_from_chat_retains_only_the_named_route(fleet, monkeypatch, change):
    from app import workcell_review as wc
    from dataclasses import replace
    from orchestrator.approval_binding import fingerprint
    from tests.unit.test_support_free_pickup import workcell_controller
    from app import planning_printer

    fleet.config.profiles["bench"] = replace(fleet.config.profiles["bench"], label="3DP-20P-425")
    other = dict(printer="other", station="printer_right", camera="wrist", task={"task_id": "right"})
    owner, approval = workcell_controller(fleet, monkeypatch, route=other)
    approval["request"]["agreed_inputs"].update(planning_printer.spoken(owner, "425번 프린터"))
    choice = approval["request"]["agreed_inputs"]["requested_printer"]
    review = approval["request"]["review"]
    review["requested_printer"] = dict(choice)
    review["identity"] = {"printer_request_sha256": fingerprint(choice)}
    view = await wc.preview(owner, "case")
    assert view["requested_printer"] == choice
    assert [r["printer"] for r in view["routes"]] == ["bench"]
    assert view["task"] == view["routes"][0]["task"]
    if change == "station":
        view["routes"][0]["station"] = "printer_right"
    if change == "alternate":
        view["routes"] = [other]
    if change in ("station", "alternate", "width"):
        with pytest.raises(ValueError):
            wc.schedule(view, 3, 2 if change == "width" else 1, True)
        return
    if change == "identity":
        review["identity"].clear()
    if change == "settings":
        fleet.config.profiles["bench"] = replace(fleet.config.profiles["bench"], label="renamed")
    if change == "operator":
        monkeypatch.setattr(wc, "existing_printer_target", lambda c: "other")
    if change:
        with pytest.raises(ValueError, match="printer"):
            await wc.preview(owner, "case")
        return
    confirm = wc.Confirmation(
        pending_id="case",
        revision=view["revision"],
        confirmed=True,
        specimens=3,
        parallel_printers=1,
        parameters=wc.Parameters(speed_mm_min=50.0, load_range_kgf=2000, end_displacement_mm=35.0),
        transfer_fit_confirmed=True,
        removal_confirmed=True,
        empty_pan_confirmed=True,
        support_free_pickup_confirmed=True,
    )
    await wc.confirm(owner, confirm)
    stored = await wc.for_execution(owner, approval, approval["request"]["agreed_inputs"])
    assert stored["schedule"]["routes"] == view["routes"]
    assert stored["schedule"]["width"] == 1 and stored["schedule"]["limit"] == 3
    assert stored["mtc_task"] == view["task"]


@pytest.mark.parametrize("change", ["", "other", "trial", "unauthorized"])
def test_review_survives_lower_bed_for_the_same_proposed_printer_and_trial(monkeypatch, change):
    from copy import deepcopy
    from app import lower_bed_review as bed
    from tests.unit.test_lower_bed_review import example

    c, d, store, preview, applied, graph, _ = example(monkeypatch)
    req = d.pending["request"]
    req["agreed_inputs"].update(
        requested_printer=dict(profile_id="450", label="3DP-20P-450", station="printer_right", revision=7),
        requested_trial=dict(load_range_kgf=2000, speed_mm_min=50.0, end_displacement_mm=35.0),
    )
    if change == "unauthorized":
        req["agreed_inputs"]["print"] = {"start_immediately": True}

    def render(owner, inputs, admitted, *, include_route):
        return dict(
            identity=dict(setup_revision=store.number, graph_digest="g", options_digest="o"),
            requested_printer=deepcopy(admitted["requested_printer"]),
            requested_trial=deepcopy(admitted["requested_trial"]),
            graph=deepcopy(graph),
        )

    monkeypatch.setattr(bed, "research_review", render)
    req["review"] = bed._render(c, d.pending)
    if change == "other":
        preview.before.target = "425"
    if change == "trial":
        req["agreed_inputs"]["requested_trial"]["speed_mm_min"] = 20
    held = bed.capture(c, preview, 15)
    if change:
        assert held is None
        return
    assert held
    store.number = 18
    assert bed.refresh(c, held, applied)
    assert d.pending["pending_id"] != "first"
    assert d.pending["request"]["agreed_inputs"] == req["agreed_inputs"]
    assert c._workcell_review == (None, 0, {})


@pytest.mark.parametrize("catalog", [False, True])
def test_named_printer_uses_its_own_saved_profile_and_calibration(pair, tmp_path, monkeypatch, catalog):
    from dataclasses import replace
    from app import planning_printer
    from app.control import design_inputs
    from tests.unit.test_specimen_queue import owner
    from utils.printer_profile import save_print_profile
    from utils.runtime_paths import current_paths
    from orchestrator.state import Mode

    c = owner(tmp_path)
    c._state.mode = Mode.LIVE
    c._paths = replace(current_paths(), memory_root=pair.memory_root)
    monkeypatch.setattr(c, "_bound_printer", lambda _: pair)
    monkeypatch.setattr(design_inputs, "load_all_configs", lambda *a, **kw: {})
    monkeypatch.setattr(
        design_inputs.PrinterDeviceBridgeManager, "from_devices_config", lambda *a, **kw: pair
    )
    for key, name, leveling in (("bench", "425", True), ("peer", "450", False)):
        p = pair.config.profiles[key] = replace(pair.config.profile(key), label=f"3DP-20P-{name}")
        save_print_profile(
            dict(
                bed_leveling_enabled=leveling,
                flow_calibration_enabled=not leveling,
                first_layer_speed_mm_s=10.0 if leveling else 20.0,
            ),
            path=pair.profile_root(p) / "printer_profile.json",
        )
    assert pair.fleet_selection()[0].profile_id == "bench"
    picked = planning_printer.spoken(c, "프린터 450번으로")
    base = dict(
        candidate_id="new",
        specimen_id="new-part",
        geometry_type="gyroid",
        specimen_size_mm=[50.0] * 3,
        material="PLA",
    )
    constraints = dict(**picked, material="PLA", print=dict(start_immediately=True))
    if catalog:
        from workspaces.design.agent_inputs import resolve_agent_inputs

        base["geometry_request"] = resolve_agent_inputs(
            {**base, "geometry_parameters": {"cell_size_mm": 10.0, "wall_thickness_mm": 0.8}},
            memory_root=pair.memory_root,
        )["geometry_request"]
        constraints["geometry_request"] = base["geometry_request"]
    approved = c._with_validated_printer_defaults(constraints)
    assert approved["first_layer_speed_mm_s"] == 20.0
    assert approved["printer_profile_id"] == "peer"
    spec = c._build_geometry_spec(base_spec=base, constraints=approved)
    assert spec["printer_profile_id"] == "peer"
    assert spec["print"]["bed_leveling"] is False and spec["print"]["flow_cali"] is True
    assert spec["printer_selection"]["active_profile_id"] == "bench"
    assert pair.fleet_selection()[0].profile_id == "bench"


@pytest.mark.parametrize(
    "text",
    [
        "450번 미출력 하강 후 쭉 이어서 ㄱㄱ",
        "425번은 출력 없이 베드만 하강하고 이송·계량",
        "50×50×50mm 미출력 베드 하강 후 압축시험",
        "lower the bed without printing on printer 450",
        "no-print bed lowering, then weigh and compress",
    ],
)
def test_no_print_bed_request_is_supplied_intake(text):
    from app.planning_dialogue import _existing_specimen

    assert _existing_specimen(text)


@pytest.mark.parametrize(
    "text",
    [
        "첫 층 출력 후 베드 하강",
        "시편 미출력 원인이 뭐야?",
        "미출력 하강 말고 새로 출력",
        "출력할 거야. 기존 시편은 말고",
        "어제 미출력 하강했는데 오늘은 새로 출력",
        "do not lower the bed without printing",
        "미출력 하강하지 말고 설계부터",
    ],
)
def test_other_print_instructions_do_not_become_supplied_intake(text):
    from app.planning_dialogue import _existing_specimen

    assert not _existing_specimen(text)


@pytest.mark.parametrize(
    "text",
    [
        "425번과 450번 프린터 두 대에 시편 총 8개",
        "425번, 450번 프린터에서 병렬로 LHS 3개 이후 BO 4개",
        "3DP-20P-425 및 3DP-20P-450에서 각각 출력",
        "print on both printers 425 and 450",
    ],
)
def test_two_named_beds_are_bound_together_and_revalidated(tmp_path, monkeypatch, text):
    from app import planning_printer

    d = dialogue(tmp_path)
    profiles, _ = register(d, monkeypatch)
    agreed = d._updates([], text, "plan_active_workflow")
    assert agreed["parallel_printers"] == 2
    if "LHS" in text:
        assert agreed["specimen_count"] == 7 and agreed["initial_design_size"] == 3
    elif "총" not in text:
        assert "specimen_count" not in agreed
    choice = planning_printer.requested(d.controller, agreed)
    assert [r["profile_id"] for r in choice["profiles"]] == ["p_a", "p_b"]
    routes = [
        {"printer": name, "station": p.station, "task": {"task_id": "mtc_" + name}}
        for name, p in profiles.items()
    ]
    planning_printer.match(choice, routes[::-1])
    with pytest.raises(planning_printer.PrinterReview):
        planning_printer.match(choice, routes[:1])
    with pytest.raises(planning_printer.PrinterReview):
        planning_printer.requested(d.controller, {**agreed, "parallel_printers": 1})
    with pytest.raises(planning_printer.PrinterReview):
        planning_printer.requested(d.controller, {**agreed, "existing_specimen": True})
    profiles["p_b"].revision += 1
    with pytest.raises(planning_printer.PrinterReview):
        planning_printer.requested(d.controller, agreed)


@pytest.mark.parametrize(
    "text", ["425번 또는 450번 프린터", "프린터 425 또는 450", "425번과 450번 프린터 중 하나"]
)
def test_alternatives_do_not_silently_pin_one_bed(tmp_path, monkeypatch, text):
    from app import planning_printer

    d = dialogue(tmp_path)
    register(d, monkeypatch)
    with pytest.raises(planning_printer.PrinterReview):
        d._updates([], text, "plan_active_workflow")


def test_no_absent_or_implicit_print_deadline_in_chat(tmp_path):
    d = dialogue(tmp_path)
    assert "max_print_time_min" not in d.fields()
    assert not [key for key, field in d.fields().items() if field["type"] == "NoneType"]


@pytest.mark.parametrize(
    "text",
    [
        "425번에서 50×50×50 mm Gyroid를 무서포트로 출력",
        "425 프린터에서 시편 총 3개",
        "425번으로 PLA 출력, 50mm 시편",
        "printer 425 without supports",
        "425번으로. 변위 35mm",
        "프린터 425로 서포트 없이 출력",
        "지난 실험은 450번 프린터. 이번에는 425번 프린터만",
    ],
)
def test_explicit_target_with_dimensions_or_no_support(tmp_path, monkeypatch, text):
    d = dialogue(tmp_path)
    register(d, monkeypatch)
    updates = d._updates([], text, "change_setup")
    assert updates["requested_printer"]["profile_id"] == "p_a"
    assert "parallel_printers" not in updates
    assert updates.get("specimen_count") == (3 if "총 3개" in text else None)


@pytest.mark.parametrize(
    "text",
    [
        "프린터 425.0mm/s",
        "프린터 425°C",
        "프린터 425 g",
        "프린터 425 kgf",
        "프린터 425회",
        "프린터 425대",
        "프린터 425번 작업 상태",
        "프린터 425,450 mm",
        "작업 425번에서 450번으로 이력 이동",
        "프린터 425 × 450 mm",
        "프린터 425번째 작업",
        "425번 테스트 결과를 보여줘",
        "시편 425번이나 450번을 프린터에 올려",
    ],
)
def test_measurements_and_unrelated_numbers_do_not_pin_any_route(tmp_path, monkeypatch, text):
    from app.planning_printer import spoken

    d = dialogue(tmp_path)
    register(d, monkeypatch)
    assert not spoken(d.controller, text)


@pytest.mark.parametrize("pin", [True, False])
def test_previous_machine_options_do_not_follow_another_run(tmp_path, monkeypatch, pin):
    from tests.unit.test_specimen_queue import owner
    from app import planning_printer

    c = owner(tmp_path)
    d = NS(controller=c)
    profiles, _ = register(d, monkeypatch)
    old = planning_printer.spoken(c, "프린터 425번")
    fresh = planning_printer.spoken(c, "프린터 450번") if pin else {}
    monkeypatch.setattr(
        c,
        "_planning_design_history",
        lambda: [
            {
                "role": "operator",
                "conversation_input": True,
                "constraints": dict(
                    **old,
                    printer_profile_id="p_a",
                    printer_selection={"active_profile_id": "p_a"},
                    requested_trial={"speed_mm_min": 20},
                    first_layer_speed_mm_s=7.0,
                    bed_leveling_enabled=False,
                    print={"printer_profile_id": "p_a"},
                    specimen_placement="old",
                    material="PLA",
                ),
            }
        ],
    )
    monkeypatch.setattr(
        c,
        "_validated_printer_defaults",
        lambda **kw: dict(
            printer_profile_id=kw.get("profile_id", "p_b"),
            first_layer_speed_mm_s=24.0,
            bed_leveling_enabled=True,
        ),
    )
    got = c._planning_design_handoff_readiness(
        goal="maximize energy absorption", constraints={**fresh, "first_layer_speed_mm_s": 22.0}
    )["constraints"]
    assert got["printer_profile_id"] == "p_b" and got["bed_leveling_enabled"] is True
    assert got["material"] == "PLA" and got["first_layer_speed_mm_s"] == 22.0
    assert not any(k in got for k in ("printer_selection", "print", "requested_trial", "specimen_placement"))
    assert got.get("requested_printer") == fresh.get("requested_printer")


@pytest.mark.parametrize(
    "text, expected",
    [
        ("450번 미출력 하강 후 기존 50×50×50 mm 시편으로 에너지 흡수량 압축시험 계획을 잡아줘.", True),
        ("450번 미출력 하강 후 쭉 이어서 ㄱㄱ", True),
        ("425번은 출력 없이 베드를 내리고 기존 시편으로 계속", True),
        ("Lower the bed without printing on printer 450 and plan a compression test.", True),
        ("미출력 하강 대신 실출력 실험 경로를 설계해줘.", False),
        ("어제 425번 미출력 하강 후 압축했어.", False),
        ("450번 미출력 하강을 포함한 새로운 경로를 설계해줘.", False),
        ("425번 미출력 하강 가능해?", False),
        ("450번 미출력 하강한 이유를 알려줘", False),
        ("Create a new workflow to lower the bed without printing", False),
        ("450번 프린터에 맞게 새 실험 계획을 만들어줘", False),
    ],
)
async def test_empty_bed_plan_goes_to_review_on_the_current_graph(text, expected):
    from agents.core.orchestrator.decision import classify_chat_request
    from tests.unit.test_orchestrator_decision import Model, state

    model = Model(dict(intent="infer_experiment_route", reason="route", pending_id=None))
    result = await classify_chat_request(
        state(),
        model,
        message=text,
        pending_id=None,
        context=dict(route_design=True, planning_questions=True, request={}),
    )
    assert result["intent"] == ("plan_active_workflow" if expected else "infer_experiment_route")
    assert result["pending_id"] is None


@pytest.mark.parametrize("pair", [False, True])
def test_readback_answers_all_reviewed_workcell_fields_without_assuming_dispatch(pair):
    from app.planning_context import workcell_readback
    from copy import deepcopy

    right = dict(label="3DP-20P-450", profile_id="private", station="printer_right", revision=7)
    left = dict(label="3DP-20P-425", profile_id="other", station="printer_left", revision=6)
    proposal = dict(policy="auto", profiles=[left, right]) if pair else right
    data = dict(
        requested_printer=proposal,
        requested_trial={"speed_mm_min": 50, "load_range_kgf": 2000},
        requested_schedule={"parallel_printers": 2 if pair else 1, "specimens": 6},
    )
    pending = dict(
        purpose="run_review",
        request=dict(review=data, agreed_inputs=dict(requested_printer=proposal, initial_design_size=3)),
    )
    before = deepcopy(pending)
    text, status = workcell_readback("어느 프린터와 시험 조건으로 계획했어?", pending)
    assert status == "workcell_review" and "450" in text and "오른쪽" in text
    assert ("425" in text) is pair and ("왼쪽" in text) is pair
    assert "2,000 kgf" in text and "50 mm/min" in text and "미지정" in text
    assert "private" not in text and "other" not in text
    result = workcell_readback("지금 계획 중인 프린터, 총 시편 수량과 LHS 개수는?", pending)[0]
    assert "6개" in result and "3개" in result
    assert "right" in workcell_readback("Which printer is in the plan?", pending)[0]
    assert workcell_readback("시험 속도를 알려줘", pending)[1] == "trial_review"
    for q in [
        "프린터 연결 상태는?",
        "프린터를 변경해줘",
        "이전 실험에서 어느 프린터였어?",
        "어제 프린터를 몇 대 사용했어?",
        "Which printers are online?",
    ]:
        assert not workcell_readback(q, pending)[0]
    assert pending == before


@pytest.mark.parametrize(
    "text, value, quote",
    [
        ("425번 프린터에 무서포트로 출력할 거야.", "425", "425번 프린터"),
        ("프린터를 450번 프린터로 변경해줘", "450번", "450번 프린터"),
        ("3DP-20P-425에서 출력", "3DP-20P-425", "3DP-20P-425"),
        ("프린터는 425번과 450번 두 대에 병렬로", "425번과 450번", "425번과 450번"),
        ("프린터 450 사용", "450", "450"),
    ],
)
def test_real_model_bed_echo_does_not_override_slicer_model(tmp_path, monkeypatch, text, value, quote):
    from tests.unit.test_chat_schedule import row

    d = dialogue(tmp_path)
    register(d, monkeypatch)
    fields = {**d.fields(), "printer_model": {"type": "str"}}
    monkeypatch.setattr(d, "fields", lambda: fields.copy())
    proposed = d._updates([row("printer_model", value, quote)], text, "change_setup")
    assert "printer_model" not in proposed and proposed["requested_printer"]
    assert "printer_model" not in d._model_fields(text, {})
    with pytest.raises(ValueError):
        d._updates([row("printer_model", "999", quote)], text, "change_setup")
    with pytest.raises(ValueError):
        d._updates([row("printer_model", value, "other")], text, "change_setup")
    assert d._updates(
        [row("printer_model", "Bambu Lab X2D", "Bambu Lab X2D")],
        "프린터 기종은 Bambu Lab X2D",
        "change_setup",
    ) == {"printer_model": "Bambu Lab X2D"}


def test_restored_id_may_not_enter_slicer_as_model(tmp_path, monkeypatch):
    from app import planning_printer

    d = dialogue(tmp_path)
    register(d, monkeypatch)
    choice = planning_printer.spoken(d.controller, "프린터 450")
    with pytest.raises(planning_printer.PrinterReview):
        planning_printer.requested(d.controller, {**choice, "printer_model": "450"})


def test_confirming_one_named_printer_cannot_create_a_specimen_or_change_lhs(tmp_path, monkeypatch):
    from tests.unit.test_chat_schedule import row

    d = dialogue(tmp_path)
    register(d, monkeypatch)
    text = "시편 총 8개 중 초기 LHS 4개, 나머지는 BO로 탐색하고 425번 프린터에 무서포트로 출력할 거야."
    echo = row("parallel_printers", 1, "425번 프린터")
    agreed = d._updates([], text, "plan_active_workflow")
    assert d._updates([echo], text, "plan_active_workflow") == agreed
    assert "parallel_printers" not in agreed
    for key, value in (("parallel_printers", 2), ("specimen_count", 1), ("initial_design_size", 2)):
        with pytest.raises(ValueError):
            d._updates([row(key, value, "425번 프린터")], text, "plan_active_workflow")
    both = d._updates([], "425번과 450번 모두 병렬로 출력", "change_setup")
    d.values = lambda: {**agreed, **both}
    replacement = d._updates([], "450번 프린터만 사용", "change_setup")
    assert (
        replacement["parallel_printers"] == 1
        and replacement["requested_printer"]["station"] == "printer_right"
    )
    assert not {"specimen_count", "initial_design_size"}.intersection(replacement)
    with pytest.raises(ValueError):
        d._updates([echo], "425번 프린터로 두 대 병렬, 프린터 2대", "change_setup")


def test_second_model_turn_can_echo_a_label_but_never_select_a_device(tmp_path, monkeypatch):
    from tests.unit.test_chat_schedule import row

    d = dialogue(tmp_path)
    profiles, _ = register(d, monkeypatch)
    first = d._updates([], "프린터 425번", "change_setup")
    d.values = lambda: first
    text = "계획에서 사용할 프린터를 450번 프린터로 변경해줘."
    quote = "450번 프린터"
    result = d._updates([row("requested_printer", {"label": "3DP-20P-450"}, quote)], text, "change_setup")
    assert result == d._updates([], text, "change_setup")
    assert result["requested_printer"]["revision"] == profiles["p_b"].revision
    assert result["requested_printer"]["station"] == "printer_right"
    for value in (
        {"label": "3DP-20P-425"},
        {"label": "3DP-20P-450", "profile_id": "p_a"},
        {"label": "3DP-20P-450", "revision": 99},
        {"station": "printer_right"},
    ):
        with pytest.raises(ValueError):
            d._updates([row("requested_printer", value, quote)], text, "change_setup")
    with pytest.raises(ValueError):
        d._updates(
            [row("requested_printer", {"label": "3DP-20P-450"}, "이전")], "이전 프린터 유지", "change_setup"
        )
