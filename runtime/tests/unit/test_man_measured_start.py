"""A registered reader can request planning. It cannot grant transfer readiness."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from agents.manipulation import preparation
from app.rs_after_park import idle_for_printer
from tests.unit.test_man_initial_sync import prepare
from tests.unit.test_man_continuation import services

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("handoff_no_external")]


def pending():
    return dict(controller=dict(connected=True, state="disabled", enabled=False, interrupted=True,
                                input_source="direct", measured_start_pending=True),
                planning=dict(connected=False, state="stale", lifecycle=dict(phase="startup_failed")),
                vision=dict(connected=False), tasks=dict(connected=False), workcell=dict(connected=False))


async def test_reader_only_before_printer_and_one_reviewed_planning_start(monkeypatch):
    row = pending()
    call = Mock(return_value=dict(services=row))
    await idle_for_printer(SimpleNamespace(tools=SimpleNamespace(call=call)))
    call.assert_called_once_with("lerobot.manipulation.services", {})
    assert preparation._inspect(row) == "planning"
    operation, run, decision, starts = prepare(monkeypatch, [row, row, services("sync"), services("ready")])
    await operation
    decision.assert_awaited_once()
    status = decision.await_args.args[3]["status"]
    assert status["first_required"] == "planning" and status["measured_start_pending"] is True
    assert starts == ["planning"] and run.run_metadata["rs_preparation"]["phase"] == "verifying"
    assert "measured_start_pending" not in run.run_metadata["rs_preparation"]


@pytest.mark.parametrize("change", ["unknown", "enabled", "off_unconfirmed", "busy", "active", "tasks",
                                  "planning", "vision", "workcell", "starting", "starting_services",
                                  "stopping", "cleanup_failed", "container"])
async def test_does_not_authorize_an_active_or_unrecognized_owner(change):
    row = pending()
    if change == "unknown":
        row["controller"].pop("measured_start_pending")
    if change in ("enabled", "off_unconfirmed"):
        row["controller"][change] = True
    if change == "active":
        row["tasks"]["status"] = dict(active_run="other")
    if change == "busy":
        row["vision"]["busy"] = True
    if change in ("tasks", "planning", "vision", "workcell"):
        row[change]["connected"] = True
    if change in ("starting", "starting_services", "stopping", "cleanup_failed"):
        row["planning"]["lifecycle"]["phase"] = change
    if change == "container":
        row["planning"]["container_running"] = True
    with pytest.raises(RuntimeError):
        preparation._inspect(row)


@pytest.mark.parametrize("case", ["no_approval", "declined", "no_reader", "new_reader", "busy"])
async def test_same_approval_and_owner_required(monkeypatch, case):
    ordinary = pending()
    ordinary["controller"] = dict(connected=False, state="stale")
    first = ordinary if case == "new_reader" else pending()
    last = ordinary if case == "no_reader" else services("busy") if case == "busy" else pending()
    operation, run, _, starts = prepare(monkeypatch, [first, last],
                                        approved=case != "no_approval", accepted=case != "declined")
    with pytest.raises(RuntimeError):
        await operation
    assert starts == [] and run.run_metadata["rs_preparation"]["phase"] == "blocked"
