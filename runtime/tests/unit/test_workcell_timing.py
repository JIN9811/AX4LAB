"""Queue timing stays observational. Native decisions are simulated separately."""

import json

from app.specimen_pipeline import project
from app.workcell_timing import display_pipeline, latest_comparison, record_step
from orchestrator.state import OrchestratorState, Stage
from scripts.workcell_clock.agent_profile import summarize
from scripts.workcell_clock.dispatch import forecast
from utils.utm_clear_cycle import scope


def test_timing_follows_specimen_and_session():
    state = OrchestratorState(run_id="a", experiment_id="virtual")
    state.current_experiment_spec = {"specimen_id": "one"}
    row = {
        "n": 1,
        "spec": state.current_experiment_spec,
        "route": {"printer": "p1", "station": "printer_left"},
        "status": "testing",
        "design": {},
        "timing": {"fabrication_started": "2024-02-29T00:00:00Z"},
    }
    project(state, {"width": 2, "limit": 10}, [row])
    queue = state.run_metadata["specimen_pipeline"]
    for stage in (Stage.MANIPULATION, Stage.EQUIPMENT, Stage.EQUIPMENT):
        with record_step(state, stage):
            pass
    state.run_metadata["utm_clear_execution"] = scope(state)
    with record_step(state, Stage.MANIPULATION):
        entry = display_pipeline(state, queue)["items"][0]
        assert "end" not in entry["stage_times"][-1]
    assert [e["stage"] for e in entry["stage_times"]] == ["load", "test", "unload"]
    assert all(e["end"] >= e["start"] for e in entry["stage_times"])
    assert entry["fabrication_started"] == row["timing"]["fabrication_started"]
    assert "stage_times" not in queue["items"][0]
    state.run_id = "other"
    assert "stage_times" not in display_pipeline(state, queue)["items"][0]


def test_no_comparison_does_not_affect_live_timing(tmp_path):
    assert latest_comparison(tmp_path) is None
    folder = tmp_path / "workcell_timing"
    folder.mkdir()
    for raw in ("{", '{"schema":"legacy"}', "[]"):
        (folder / "summary.json").write_text(raw)
        assert latest_comparison(tmp_path) is None


def test_same_finish_time_allows_more_measurements():
    d = {
        "readback": 30,
        "clear": 40,
        "analysis": 95,
        "decision": 55,
        "guardian": 45,
        "design": 50,
        "prepare": 48,
    }
    inputs = {"rows": [{"durations": d}], "mtc": [{"seconds": 76, "side": "Unload"}]}

    def choices(delay):
        return forecast(inputs, 4, print_s=7200, test_s=1800, unavailable_s=delay)["choices"]

    early, late = choices(0).values()
    assert early["estimated_print_finish_s"] < late["estimated_print_finish_s"]
    early, late = choices(2700).values()
    assert early["estimated_print_finish_s"] == late["estimated_print_finish_s"]
    assert (early["measured"], early["pending"]) == (3, 2)
    assert (late["measured"], late["pending"]) == (4, 1)


def test_harness_waits_count_resumes_once(tmp_path):
    path = tmp_path / "structured.jsonl"

    def event(i, name):
        return json.dumps(
            {
                "event_type": "execution.task." + name,
                "timestamp": f"2024-02-29T00:00:00.{i:03d}+00:00",
                "payload": {
                    "task_id": "a",
                    "module_id": "design",
                    "native_ms": 4,
                    "native_sessions": 1,
                },
            }
        )

    path.write_text(
        "\n".join(
            event(i, n)
            for i, n in enumerate(
                ["queued", "running", "waiting_for_tool", "queued", "running", "completed"]
            )
        )
    )
    report = summarize(path)
    assert report["starts"] == 2 and report["sum_queue_ms"] == 2
    assert report["module_totals"]["design"] == {"native_ms": 4, "sessions": 1}
