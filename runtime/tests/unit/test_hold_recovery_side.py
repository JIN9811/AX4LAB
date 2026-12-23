"""A MAN approval never widens from one motor bank to the pair."""
import pytest

from tests.unit.test_hold_recovery import SIDES, rig, run  # noqa: F401


def single(rig, side):
    s = rig.state
    detail = f"Motor 3 on can{int(side == 'left')}: no fresh mode 2 status"
    s.update(single_arm_reset=True, off_unconfirmed=[], fault=f"{side}: {detail}",
             side_errors={side: detail}, first_fault_timing={side: dict(error=detail, timestamp=s["timestamp"]-1)})
    rig.publish()

    class Owner(rig.plan.Manager):
        def service(self, op, arm="both"):
            rig.calls.append((op, arm))
            assert rig.lock and arm == side
            if op == rig.fault_after:
                raise RuntimeError("ambiguous reply")
            if op == "torque-off":
                s["released_sides"] = [side]
            elif op == "reset-errors":
                assert s["released_sides"] == [side]
                s.update(fault="", first_fault_timing={}, side_errors={})
            elif op == "torque-on":
                assert not s["fault"]
                s["released_sides"] = []
            elif op == "rearm":
                assert not s["released_sides"]
                s["hold_requested"] = False
            else:
                raise AssertionError(op)
            rig.modify(op, s)

    rig.plan.Manager = Owner


@pytest.mark.parametrize("side", SIDES)
def test_only_incident_arm_cycles(rig, side):
    single(rig, side)
    identity = rig.module.inspect(rig.provider)
    assert identity["reset_side"] == identity["side"] == side
    result = run(rig, identity=identity)
    assert result["armed"] and result["hold_verified"]
    assert rig.calls == [(op, side) for op in ("torque-off", "reset-errors", "torque-on", "rearm")]


@pytest.mark.parametrize("change", ["absent", "disabled", "unknown", "partial", "unconfirmed"])
def test_new_scope_cannot_fall_back_to_pair(rig, change):
    single(rig, "left")
    identity = rig.module.inspect(rig.provider)
    if change == "absent":
        rig.state.pop("single_arm_reset")
        rig.state.pop("off_unconfirmed")
    if change == "disabled":
        rig.state["single_arm_reset"] = False
    if change == "unknown":
        rig.state["single_arm_reset"] = 1
    if change == "partial":
        rig.state.pop("off_unconfirmed")
    if change == "unconfirmed":
        rig.state["off_unconfirmed"] = ["right"]
    rig.publish()
    with pytest.raises(rig.module.RecoveryError):
        run(rig, identity=identity)
    assert not rig.calls


@pytest.mark.parametrize("phase", ["torque-off", "reset-errors"])
@pytest.mark.parametrize("change", ["scope", "off", "released", "gravity", "stale", "velocity", "unavailable", "timeout"])
def test_incomplete_target_off_or_lost_opposite_hold_stops_at_that_step(rig, phase, change):
    single(rig, "right")

    def modify(op, s):
        if op != phase:
            return
        if change == "scope":
            s.pop("single_arm_reset")
            s.pop("off_unconfirmed")
        if change == "off":
            s["off_unconfirmed"] = ["right"]
        if change == "released":
            s["released_sides"] = list(SIDES)
        if change == "gravity":
            s["gravity_ready"] = False
        if change == "stale":
            s["control_timing"]["arms"]["left"]["feedback_age_ms"] = 101.
        if change == "velocity":
            s["commanded_velocity"]["left"][0] = .1
        if change == "unavailable":
            s["support_torque"].pop("left")

    rig.modify = modify
    if change == "timeout":
        rig.fault_after = phase
    with pytest.raises(rig.module.RecoveryError):
        run(rig)
    assert rig.calls == [("torque-off", "right")] + ([("reset-errors", "right")] if phase == "reset-errors" else [])


@pytest.mark.parametrize("side", SIDES)
def test_approval_scope_persists_and_cannot_be_reused_for_pair_or_opposite(rig, side):
    import json
    from app import hold_review
    from tests.unit.test_man_hold import example
    from agents.manipulation.decision import _service_prompt

    single(rig, side)
    state, _ = example()
    identity = rig.module.inspect(rig.provider)
    version = "a"*64
    req = hold_review.Approval(version=version, incident=hold_review.identity(state, version, identity),
        empty=True, hands=True, support=True, attending=True, restore_hold=True)
    persisted = json.loads(json.dumps(identity))
    assert hold_review.approved(state, req, persisted)
    prompt = _service_prompt("recover_rs_hold", {"status": {"incident": persisted}}, {})
    assert f"only on the {side} arm" in prompt and "both torques" not in prompt
    legacy = {k:v for k,v in persisted.items() if k != "reset_side"}
    assert not hold_review.approved(state, req, legacy)
    assert "both torques" in _service_prompt("recover_rs_hold", {"status":{"incident":legacy}}, {})
    for target in ("both", "left" if side == "right" else "right"):
        invalid = dict(persisted, reset_side=target)
        assert not hold_review.approved(state, req, invalid)
        with pytest.raises(ValueError):
            _service_prompt("recover_rs_hold", {"status":{"incident":invalid}}, {})
    assert not rig.calls


@pytest.mark.asyncio
@pytest.mark.parametrize("side", [*SIDES, None])
async def test_native_proposal_binds_stored_incident_without_model_arm_arguments(rig, side, monkeypatch):
    import json
    from types import SimpleNamespace as NS
    from agents.manipulation import decision
    from app import hold_review
    from tests.unit.test_man_hold import example

    if side:
        single(rig, side)
    state, _ = example()
    incident = json.loads(json.dumps(rig.module.inspect(rig.provider)))
    version = "b"*64
    req = hold_review.Approval(version=version, incident=hold_review.identity(state, version, incident),
        empty=True, hands=True, support=True, attending=True, restore_hold=True)
    status = dict(operator=req.model_dump(), incident=incident, controller_idle=True, robot_idle=True,
                  transfer_complete=True, plc_normal=True, experiment_paused=True)

    class Native:
        native = True
        last_call = NS(id="offline-call")

        def __init__(self, *args, **kwargs):
            pass

        def prompt_tools(self, tools):
            return tools

        async def complete(self, prompt, tools, *, refs, **kwargs):
            assert set(tools["recover_rs_hold"]) == {"proposal_id"}
            assert json.loads(prompt.split("\nCONTEXT:\n")[1])["task"]["status"]["incident"] == incident
            return NS(model="offline", raw={}, text=json.dumps(dict(tool="recover_rs_hold",
                arguments=tools["recover_rs_hold"], reason="matches", evidence_refs=refs)))

    monkeypatch.setattr(decision, "OwnerDecision", Native)
    result = await decision.select_manipulation_tool(state, NS(), "recover_rs_hold",
                                                      dict(task_id="recover_rs_hold", status=status))
    assert hold_review.authorized(state, req, incident, result), result.get("error")
    assert not rig.calls


@pytest.mark.parametrize("peer_ok", [True,False])
def test_independent_gravity_blends(rig, peer_ok):
    single(rig, "left")
    def actual_status(op, s):
        s["gravity_ready"] = not s["released_sides"]
        s["gravity_ready_by_side"] = dict(left=s["gravity_ready"], right=peer_ok)
    rig.modify = actual_status
    if peer_ok:
        assert run(rig)["hold_verified"]
    else:
        with pytest.raises(rig.module.RecoveryError):
            run(rig)
        assert rig.calls == [("torque-off", "left")]
