"""Normal stage transitions are pending work. Failures and real blockers remain visible."""

import pytest
from agents.manipulation.agent import ManipulationAgent
from agents.specimen.agent import SpecimenMakingAgent
from agents.design.agent import DesignAgent
from orchestrator.state import OrchestratorState, Stage, Mode
from policies.guardian_gate import _collect_alarm_signals


def state():
    return OrchestratorState(
        run_id="run-one", experiment_id="experiment-one", stage=Stage.MANIPULATION, mode=Mode.LIVE
    )


@pytest.mark.parametrize("action", ["lower_bed", "normal"])
def test_no_unrequested_eject_warning_or_credit(action):
    result = report(action)
    assert not any(row["gate"] == "ejection" for row in result["quality_gates"])
    assert result["process_plan"]["ejection_policy"]["status"] == "not_requested"
    assert any(row["gate"] == "execution_gate" for row in result["quality_gates"])


@pytest.mark.parametrize(
    "action,fault",
    [
        ("auto_eject", {}),
        ("lower_bed", {"actuation_performed": True}),
        ("lower_bed", {"ok": False}),
        ("lower_bed", {"failure_code": "EJECT_FAILED"}),
        ("lower_bed", {"actuation_performed": None}),
        ("lower_bed", {"status": "unknown"}),
    ],
)
def test_ejection_contradictions_and_unverified_status_remain_visible(action, fault):
    row = next(r for r in report(action, fault)["quality_gates"] if r["gate"] == "ejection")
    assert row["status"] in ["warn", "blocked", "fail"]


def report(action, fault=None):
    auto = action == "auto_eject"
    printer = dict(
        ok=True,
        provider="bambulab_x2d",
        autoejection=dict(requested=auto, enabled=auto, post_print_action=action),
        print_result=dict(status="started", ok=True, post_print_action=action),
        ejection_result={
            **dict(status="not_requested", actuation_performed=False),
            **(fault or {}),
        },
    )
    return SpecimenMakingAgent()._build_fabrication_report(
        state=state(),
        spec=dict(specimen_id="part"),
        candidate="c",
        specimen_id="part",
        geometry_result={},
        mesh_result={},
        manufacturability_result={},
        handoff_result={},
        experiment_response={},
        printer_response=printer,
        printer_payload={"ejection": {"enabled": auto}},
        protocol_note="",
        live_gui_test_spec=False,
        printer_test_path="installed_printer",
        top_cap_enabled=False,
        bottom_cap_enabled=False,
        geometry_payload={},
    )


def deferred():
    return {
        "source": "saved_mtc",
        "transfer_readiness": {
            "ready": False,
            "status": "awaiting_task_observation",
            "physical_observation_performed": False,
        },
    }


def test_mtc_wait_does_not_create_a_fictitious_negative_pickup_observation():
    agent = ManipulationAgent()
    s = state()
    s.latest_observations = deferred()
    data = agent._vision_context(s, {"fresh": True})
    assert "pickup_ready" not in data["signals"]
    assert (
        not data["pickup_target_ready"]
        and data["transfer_readiness"]["status"] == "awaiting_task_observation"
    )
    assert not _collect_alarm_signals({"vision_context": data})


@pytest.mark.parametrize("geometry_only", [True, False])
def test_non_capturing_vision_preflight_produces_no_invented_camera_signal(geometry_only):
    agent = ManipulationAgent()
    pending = {
        "camera": "not_captured", "vision_signal": {"status": "preflight_only", "signals": []},
        "transfer_readiness": {"status": "preflight_only", "ready": False,
                               "physical_observation_performed": False},
    }
    if geometry_only:
        pending["transfer_readiness"]["blocking_reason"] = "physical_specimen_not_created"
    assert "pickup_ready" not in agent._signal_map(pending)
    measured = {"signal": "pickup_ready", "value": False, "status": "blocked", "confidence": 0.0}
    assert agent._signal_map(dict(pending, agent_signals=[measured]))["pickup_ready"] == measured
    for change in ({"physical_observation_performed": True}, {"failure_code": "NO_CAMERA"},
                   {"blocking_reason": "camera_fault"}, {"pose_confidence": 0.0}):
        actual = dict(pending, transfer_readiness={**pending["transfer_readiness"], **change})
        assert agent._signal_map(actual)["pickup_ready"]["status"] == "blocked"


def test_direct_or_reported_observation_still_keeps_negative_pickup():
    agent = ManipulationAgent()
    direct = deferred()
    direct["source"] = "active_camera"
    assert agent._signal_map(direct)["pickup_ready"]["status"] == "blocked"
    actual = deferred()
    actual["agent_signals"] = [
        {"signal": "pickup_ready", "value": False, "status": "blocked", "confidence": 0.0}
    ]
    assert agent._signal_map(actual)["pickup_ready"]["status"] == "blocked"
    assert _collect_alarm_signals({"signals": agent._signal_map(actual)})


def result(**changes):
    a = ManipulationAgent()
    response = dict(
        ok=True,
        status="SUCCEEDED",
        id="abc",
        robot_run_id="abc",
        workflow="saved_mtc",
        strategy="saved_mtc",
        simulated=False,
        plan_only=False,
        task_id="printer-scale-utm-right",
        node_states={"move": "SUCCESS"},
        utm_placement=dict(robot_run_id="abc", source="mtc_terminal_utm_transfer", node_id="move"),
        execution_evidence=dict(observed=True, robot_run_id="abc"),
        research=dict(
            run_id="run-one", experiment_id="experiment-one", specimen_id="p", loop_id="loop-0"
        ),
    )
    response.update(changes)
    task_id = response["task_id"]
    preflight = dict(status="pass", warnings=[], blocking_reasons=[])
    kwargs = dict(task_id=task_id, response=response, preflight=preflight, verification={})
    decision = a._decision(**kwargs)
    machine = a._stage_machine(**kwargs)
    return a._robot_task_result(
        state=state(),
        task_id=task_id,
        payload={"specimen": {"specimen_id": "p"}},
        response=response,
        preflight=preflight,
        stage_machine=machine,
        decision=decision,
        evidence_refs=[],
        decisions=[],
    )


def test_transfer_handoff_still_requires_post_placement_vision():
    packet = result()
    assert packet["status"] == "pending"
    assert packet["handoff_status"] == "needs_post_place_vision"
    assert packet["completion_status"] == "reported_complete"
    assert packet["next_action"] == "vision_agent" and packet["requested_next_stage"] == "vision"
    assert not packet["post_place_interlock"]["ready_for_utm_snapshot"]
    assert not _collect_alarm_signals({"handoff_packet": packet})


@pytest.mark.parametrize(
    "change",
    [
        dict(ok=False, status="FAILED"),
        dict(node_states={"move": "FAILURE"}),
        dict(id="wrong"),
        dict(utm_placement={}),
        dict(utm_placement={"node_id": "other"}),
        dict(research={"specimen_id": "wrong"}),
        dict(execution_evidence={"observed": False}),
        dict(plan_only=True),
        dict(simulated=True),
        dict(status="RUNNING"),
        dict(failure_code="CONNECTION_LOST"),
    ],
)
def test_blocked_or_unverified_transfers_are_never_treated_as_normal_transitions(change):
    packet = result(**change)
    assert packet["status"] in {"warning", "blocked"}
    assert _collect_alarm_signals({"handoff_packet": packet})


def test_mandatory_manufacturing_step_is_not_a_missing_design_input():
    from agents.design.geometry_adapter import manufacturing_handoff
    from agents.design.geometry_adapter import REQUIRED_FIELDS

    selected = {k: "x" for k in REQUIRED_FIELDS}
    handoff = manufacturing_handoff(selected)
    assert handoff["required_fields_present"] and handoff["known_risks"] == []
    assert handoff["manufacturing_checks_required"] is True
    packet = DesignAgent()._design_handoff_packet(
        state=state(), selected=selected, design_report=dict(handoff_to_specimen=handoff)
    )
    assert packet["status"] == "ready" and packet["warnings"] == []
    missing = manufacturing_handoff({})
    assert not missing["required_fields_present"] and set(
        missing["missing_required_fields"]
    ) == set(REQUIRED_FIELDS)
    missing["known_risks"].append("support dependency")
    packet = DesignAgent()._design_handoff_packet(
        state=state(), selected={}, design_report=dict(handoff_to_specimen=missing)
    )
    assert packet["status"] == "blocked" and "support dependency" in packet["warnings"]
