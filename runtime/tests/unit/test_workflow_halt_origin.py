"""A step which never started must report its own hold, not a Guardian failure."""
from types import SimpleNamespace as NS

import pytest

from app.control.loop_tail import PlanningLoopTail
from experiments.workcell import Busy
from orchestrator.state import Mode, OrchestratorState, Stage
from orchestrator.step_receipt import StepReceipt


async def halt(tmp_path, case):
    state = OrchestratorState(run_id="trial", experiment_id="exp", mode=Mode.LIVE)
    spec = dict(specimen_id="part", experiment_devices={"robot": "rebot_b601_rs"})
    state.current_experiment_spec = spec
    md = state.run_metadata
    scope = dict(run_id="trial", loop_id=0, specimen_id="part")
    md["utm_clear_execution"] = dict(**scope, state="requested", session_id="removal")
    messages = []

    async def append(row, **kwargs):
        messages.append((row["content"], kwargs["message"]))

    def held():
        receipt = StepReceipt(state, "manipulation", NS(memory_root=tmp_path), tmp_path)
        with pytest.raises(Busy, match="RS_CLEARANCE_TASK_REQUIRED"):
            receipt.start()

    if case == "stale":
        held()

    async def step():
        gate = dict(run_id="trial", loop_id=0, gate_id="fresh", stage="manipulation",
                    status="allowed", decision="allow", ok_for_next_stage=True)
        md["latest_guardian_gate"] = gate
        if case == "guardian":
            gate.update(status="blocked", decision="safe_stop", reason_code="STOP_REQUESTED",
                        ok_for_next_stage=False)
        elif case not in {"stale", "unclassified"}:
            held()
            if case != "current":
                md["workcell"][case] = "other"
        state.stage = Stage.ERROR

    c = NS(_state=state, _planning_stage_label=lambda s: s.value, _is_planning_test_spec=lambda _: False,
           _planning_tail_stages=lambda _: set(Stage), _append_planning_message=append,
           _new_execution_run_loop=lambda **kwargs: NS(step=step))
    result = await PlanningLoopTail._run_planning_loop_tail(c, spec, resume_stage=Stage.MANIPULATION)
    assert not result["ok"] and result["decision"] == "error" and state.stage == Stage.ERROR
    return result, *messages[-1]


@pytest.mark.asyncio
async def test_hold_reaches_chat_and_result_when_guardian_allowed(tmp_path):
    result, content, event = await halt(tmp_path, "current")
    assert "agent=Workcell" in content and "stage=manipulation" in content
    assert "reason=RS_CLEARANCE_TASK_REQUIRED" in content and "Guardian" not in event
    assert result["failure_code"] == "RS_CLEARANCE_TASK_REQUIRED"
    assert "RS_CLEARANCE_TASK_REQUIRED" in result["message"]


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["stale", "unclassified", "stage", "run_id", "loop_id", "specimen_id", "status"])
async def test_old_or_unrelated_hold_is_not_attributed(tmp_path, case):
    result, content, event = await halt(tmp_path, case)
    assert "agent=RuntimeGraph" in content and "stage=manipulation" in content
    assert "failure_code" not in result and "Guardian" not in event
    assert "RS_CLEARANCE_TASK_REQUIRED" not in content


@pytest.mark.asyncio
async def test_real_guardian_block_retains_origin_and_code(tmp_path):
    result, content, _ = await halt(tmp_path, "guardian")
    assert "agent=GuardianAgent" in content and "reason=STOP_REQUESTED" in content
    assert result["failure_code"] == "STOP_REQUESTED"


def advisory(kind, change=None, requires_response=False, gate_decision="allow"):
    from orchestrator.supervisor import build_orchestrator_followup
    state = OrchestratorState(run_id="run", experiment_id="exp", mode=Mode.LIVE, stage=Stage.VISION)
    if kind == "request":
        target = Stage.MANIPULATION
        signal = dict(status="awaiting_task_observation", evidence_kind="acquisition_request",
                      capture_performed=False, physical_detection_claimed=False)
        observation = dict(source="saved_mtc", transfer_readiness=dict(ready=False,
                           status="awaiting_task_observation", physical_observation_performed=False))
        payload = dict(vision_tool_decision=dict(status="accepted", contract_id="embedded_pickup"))
    else:
        target = Stage.EQUIPMENT
        signal = dict(status="ready", value=True, zone_id="utm_platen", confidence=0.118,
                      confidence_basis="scaled_frame_area", frame_area=dict(width=640, height=480, pixels=6049))
        observation = dict(anomaly=False, transfer_readiness=dict(ready=True, camera_ok=True, pose_confidence=0.118),
                           vision_manipulation_completion=dict(detected=True, rollout_stopped=True))
        payload = dict(vision_decision=dict(status="accepted", scope_valid=True),
                       manipulation_result_decision=dict(status="accepted", scope_valid=True))
    signal["expires_at"] = "2100-01-01T00:00:00+00:00"
    payload.update(vision_signal=signal, observation=observation, requested_next_stage=target.value)
    if change:
        change(payload)
    return build_orchestrator_followup(
        state=state, stage=Stage.VISION, trigger="post_stage", payload=payload, next_stage=target,
        requires_response=requires_response,
        guardian_context=dict(decision=gate_decision, ok_for_next_stage=gate_decision == "allow"))


@pytest.mark.parametrize("kind", ["request", "area"])
def test_no_confidence_warning_for_non_probability_fields(kind):
    result = advisory(kind)
    assert result["status"] == "ok" and not result["concerns"]
    assert "confidence=" not in result["opinion"]
    if kind == "area":
        assert "1.97%" in result["opinion"]


@pytest.mark.parametrize("kind,change", [
    ("request", lambda p: p["vision_signal"].update(confidence=0.31)),
    ("request", lambda p: p["vision_signal"].update(capture_performed=True)),
    ("request", lambda p: p["observation"]["transfer_readiness"].update(blocking_reason="camera_fault")),
    ("area", lambda p: p["vision_signal"].update(confidence_basis="detector")),
    ("area", lambda p: p["vision_signal"].update(confidence=0.32)),
    ("area", lambda p: p["observation"].update(anomaly=True)),
    ("area", lambda p: p["vision_decision"].update(status="blocked")),
    ("area", lambda p: p["observation"]["transfer_readiness"].update(camera_ok=False)),
    ("area", lambda p: p.update(hardware_alerts=[{"severity": "critical"}])),
    ("area", lambda p: p["vision_signal"].update(expires_at="")),
    ("request", lambda p: p.update(requires_response=True)),
    ("area", lambda p: p.update(requires_human_approval=True)),
    ("area", lambda p: p["observation"].update(data_quality_low=True)),
    ("area", lambda p: p["observation"].update(human_or_obstacle_detected=True)),
])
def test_uncertain_and_contradictory_signals_still_warn(kind, change):
    assert advisory(kind, change)["status"] == "warning"


def test_vision_review_and_stop_remain_visible():
    assert advisory("request", requires_response=True)["status"] == "warning"
    assert advisory("area", gate_decision="safe_stop")["status"] == "warning"


@pytest.mark.asyncio
@pytest.mark.parametrize("change,expected", [
    ({}, "handoff"),
    ({"hardware_alerts": [{"status":"open"}]}, "warning"),
    ({"verified": False}, "warning"),
    ({"requires_response": True}, "warning"),
    ({"requires_human_approval": True}, "warning"),
    ({"safe_stop_recommended": True}, "warning"),
    ({"failure_code": "HELD"}, "warning"),
    ({"warnings": ["result_unverified"]}, "warning"),
    ({"hardware_alert": {"status": "open"}}, "warning"),
    ({"equipment_result": {"ok": False, "status": "verified_complete"}}, "warning"),
    ({"equipment_handoff": {"status": "ready_for_analysis", "ready_for_analysis": False}}, "warning"),
    ({"handoff_eligibility": {"eligible": False}}, "warning"),
    ({"equipment_report": {"blocking_reasons": ["measurement_uncertain"]}}, "warning"),
    ({"guardian_gate": {"decision": "safe_stop"}}, "warning"),
    ({"utm_data_ready": {"status": "ready", "validated": True, "sha256": "b"*64}}, "warning"),
])
async def test_chat_classifies_verified_skill_flow_without_legacy_decision(change, expected):
    state = OrchestratorState(run_id="run", experiment_id="exp", stage=Stage.EQUIPMENT, mode=Mode.LIVE)
    records = []
    payload = dict(verified=True, equipment_result=dict(ok=True, status="verified_complete", parse_ok=True),
                   equipment_report=dict(status="skill_step_complete", blocking_reasons=[],
                                         llm_workflow_review=dict(accepted=True)),
                   equipment_handoff=dict(status="ready_for_analysis", ready_for_analysis=True, validated=True,
                                          sha256="a"*64),
                   utm_data_ready=dict(status="ready", validated=True, sha256="a"*64),
                   handoff_eligibility=dict(eligible=True), guardian_gate=dict(decision="allow", ok_for_next_stage=True))
    payload.update(change)

    async def append(row, **kwargs):
        records.append(row)

    async def broadcast(event):
        pass

    def loop(*, on_event, **kwargs):
        async def step():
            await on_event(dict(type="node.completed", payload=dict(node_id="equipment", status="done", result=payload)))
            state.stage = Stage.MANIPULATION
        return NS(step=step)

    c = NS(_state=state, _planning_stage_label=lambda stage, *args: stage.value, _is_planning_test_spec=lambda _: False,
           _planning_tail_stages=lambda _: set(Stage), _append_planning_message=append, _new_execution_run_loop=loop,
           _broadcast_event=broadcast, _module_runtime_for_stage=lambda *a:{}, _planning_agent_from_payload=lambda p:"equipment_agent",
           _format_planning_stage_message=lambda *a:"report", _planning_stage_role=lambda *a:"equipment_ai")
    await PlanningLoopTail._run_planning_loop_tail(c, {}, resume_stage=Stage.EQUIPMENT, pause_after_equipment=True)
    assert records[0]["message_type"] == expected
