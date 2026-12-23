"""Guardian must not turn telemetry, supplied parts, or evaluators into prints."""

from types import SimpleNamespace as NS
from copy import deepcopy

import pytest
from app.planning_display import PlanningDisplay
from app.routes.guardian_status import bind_guardian_status
from app.specimen_pipeline import project
from orchestrator.gate_records import GateRecords
from orchestrator.state import Mode


def state():
    return dict(
        run_id="run",
        mode="live",
        stage="specimen",
        loop_count=0,
        current_experiment_spec={"specimen_id": "s2"},
        run_metadata=dict(safety_budget=dict(max_loop_count=8), tool_call_records=[]),
    )


def report(s, compact):
    before = deepcopy(s)
    data = PlanningDisplay._compact_planning_state_for_display(s) if compact else s
    fn = bind_guardian_status(NS(_approval_events_for_run=lambda rid: {}))
    out = fn(snapshot={"state": data})["safety_budget"]
    assert s == before
    return out, {r["resource"]: r for r in out["items"]}


def event(name, key, status="completed"):
    return dict(
        tool=name, call_id=key, run_id="run", status=status, result_ok=status == "completed"
    )


@pytest.mark.parametrize("compact", [False, True])
def test_empty_lower_and_polling_never_create_jobs_or_default_caps(compact):
    s = state()
    m = s["run_metadata"]
    m["specimen_result"] = dict(packet(2), existing_specimen=True)
    m["tool_call_records"] = [
        event(t, str(n), x)
        for n, t in enumerate(
            [
                "experiment.evaluate",
                "printer.start",
                "printer.auto_eject",
                "lerobot.rollout.status",
                "lerobot.rollout.stop",
                "robot.pick_place.status",
            ]
        )
        for x in ("requested", "completed")
    ]
    b, items = report(s, compact)
    assert list(items) == ["loop_count"] and items["loop_count"]["limit"] == 8
    assert b["observed"] == dict(physical_prints=0, robot_live_rollouts=0)
    assert b["status"] == "within_budget"


def packet(n):
    return dict(
        run_id="run",
        specimen_id=f"s{n}",
        printer_mode="live",
        print_result=dict(published=True, post_publish_status={"task_id": 11}),
    )


@pytest.mark.parametrize("compact", [False, True])
def test_count_per_printer_and_job_with_explicit_limits_only(compact):
    s = state()
    m = s["run_metadata"]
    m["safety_budget"].update(
        max_physical_prints=3, max_robot_live_rollouts=2, max_print_time_min=75
    )
    m["specimen_result"] = packet(2)
    rows = [
        dict(
            n=n,
            spec={"specimen_id": f"s{n}"},
            packet=packet(n),
            route={"printer": f"p{n}", "station": str(n)},
            design={},
            status="printing",
        )
        for n in range(1, 5)
    ]
    rows[2]["packet"]["print_result"]["print_body_skipped"] = True
    rows[3]["packet"]["print_result"]["published"] = False
    project(NS(run_metadata=m), dict(limit=8, width=2), rows)
    m["tool_call_records"] = [
        event("lerobot.rollout.start", "a", "requested"),
        event("lerobot.rollout.start", "a"),
        event("lerobot.rollout.start", "a"),
        event("robot.pick_place", "b", "blocked"),
        dict(event("robot.pick_place", "c"), result_ok=False),
        dict(event("lerobot.rollout.start", "d"), run_id="prior"),
    ] + [event("lerobot.rollout.status", "p")] * 20
    b, items = report(s, compact)
    assert b["status"] == "within_budget"
    assert b["observed"] == dict(physical_prints=2, robot_live_rollouts=1)
    assert items["physical_prints"]["used"] == 2 and items["robot_live_rollouts"]["used"] == 1
    assert items["print_time"]["limit"] == 75
    m["safety_budget"]["max_physical_prints"] = 1
    assert report(s, compact)[0]["status"] == "exceeded"


@pytest.mark.parametrize("compact", [False, True])
def test_normal_completion_is_not_an_overrun_and_plan_is_authoritative(compact):
    s = state()
    m = s["run_metadata"]
    m.pop("safety_budget")
    m["planning_cycle_contract"] = {"total_cycles": 8}
    s.update(loop_count=8, stage="complete")
    b, items = report(s, compact)
    assert items["loop_count"]["limit"] == 8 and items["loop_count"]["used"] == 8
    assert b["status"] == "within_budget"
    s.update(loop_count=9)
    assert report(s, compact)[0]["status"] == "exceeded"


@pytest.mark.parametrize("compact", [False, True])
def test_real_start_survives_tool_record_truncation(compact):
    s = state()
    meta = s["run_metadata"]
    owner = NS(
        _state=NS(run_id="run", mode=Mode.LIVE, run_metadata=meta),
        _append_guardian_event=lambda rec: None,
    )
    for e in [event("lerobot.rollout.start", "real-start")] * 2 + [
        event("lerobot.rollout.status", f"poll-{i}") for i in range(225)
    ]:
        GateRecords._record_tool_call_snapshot(owner, e)
    assert len(meta["tool_call_records"]) == 200
    assert report(s, compact)[0]["observed"]["robot_live_rollouts"] == 1
