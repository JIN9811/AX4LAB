"""A passive printer poll is not a change in the saved experiment decision."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from app import planning_recovery as pr
from app.control.events import RuntimeEvents


def status():
    result = dict(ok=True, tool="printer.status", status="COMMUNICATION_READY", mode="live")
    payload = dict(runtime_event_type="tool.completed", tool="printer.status", workspace="printer",
                   workflow="printer_status_monitor", agent="specimen_agent", status="COMMUNICATION_READY",
                   result=dict(result, failure_code=""), monitor_snapshot=deepcopy(result))
    return dict(event_type="tool.completed", run_id="review", layer="system", level="INFO", payload=payload)


@pytest.mark.parametrize("change", [
    "poll", "other", "warning", "command", "dispatch", "alert", "bad_result", "missing_snapshot", "hold",
    "truncated", "edited", "manual", "mismatch", "mixed",
])
def test_research_revision_after_polling(tmp_path, change):
    file = tmp_path / "structured.jsonl"
    file.write_bytes(b'{"run_id":"review"}\n')
    record = dict(journal_end=pr._journal_end(file), run_id="review")
    event = status()
    p = event["payload"]
    if change == "other": event["run_id"] = "elsewhere"
    if change == "warning": event["level"] = "WARNING"
    if change == "command": p["tool"] = "printer.start"
    if change == "dispatch": p["result"]["published"] = True
    if change == "alert": p["hardware_alert"] = {"severity": "blocking"}
    if change == "bad_result": p["result"]["ok"] = False
    if change == "missing_snapshot": del p["monitor_snapshot"]
    if change == "hold": event["event_type"] = "hold"
    if change == "manual": p["workflow"] = "manual"
    if change == "mismatch": p["run_id"] = "elsewhere"
    if change == "mixed": p["result"]["tool"] = "printer.eject"
    if change == "edited": file.write_bytes(b'{"run_id":"edited"}\n')
    with file.open("a") as stream:
        for item in [status(), event]:
            stream.write(json.dumps(item) + ("\n" if change != "truncated" else ""))
    assert pr.journal_matches(file, record) == (change == "poll")


def test_idle_status_polls_do_not_append_to_journal(tmp_path, monkeypatch):
    entries = []
    monkeypatch.setattr("app.control.events.log_system_event", lambda logger, **kw: entries.append(kw))
    controller = SimpleNamespace(_logger_bundle=SimpleNamespace(run_dir=tmp_path, logger=None))
    event = dict(status(), type="tool.completed", event_type="workspace_monitor_snapshot",
                 state={"stage": "idle"})
    RuntimeEvents._log_controller_event(controller, event)
    assert not entries and (tmp_path / "display_events.jsonl").exists()
    RuntimeEvents._log_controller_event(controller, dict(event, state={"stage": "specimen"}))
    RuntimeEvents._log_controller_event(controller, dict(event, level="ERROR"))
    assert len(entries) == 2
