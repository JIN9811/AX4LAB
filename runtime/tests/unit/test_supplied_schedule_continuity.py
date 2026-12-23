"""A different printer's health must not cancel a valid pickup."""
from copy import deepcopy

import pytest

from tests.unit.test_supplied_schedule import lab


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["unavailable", "missing_age", "invalid_age"])
async def test_fault_on_one_printer_leaves_the_other_eligible(lab, monkeypatch, fault):
    read = lab.api.dispatch.candidate

    def observe(manager, profile, claims):
        row = read(manager, profile, claims).copy()
        if profile.profile_id == "A":
            if fault == "unavailable":
                raise RuntimeError("printer unavailable")
            if fault == "missing_age":
                del row["age_sec"]
            else:
                row["age_sec"] = "unknown"
        return row

    monkeypatch.setattr(lab.api.dispatch, "candidate", observe)
    plan = await lab.api.preview(lab.service, lab.command)
    assert plan["status"] == "proposed" and plan["route"]["printer"] == "B"
    assert not plan["dispatch_allowed"] and not lab.cell.path.exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["other_available", "selected_offline", "selected_revision", "occupied"])
async def test_reviewed_pickup_stays_on_its_valid_printer(lab, monkeypatch, change):
    read = lab.api.dispatch.candidate
    ready = {"A": False, "B": True}

    def observe(manager, profile, claims):
        return dict(read(manager, profile, claims), ready=ready[profile.profile_id])

    monkeypatch.setattr(lab.api.dispatch, "candidate", observe)
    plan = await lab.api.preview(lab.service, lab.command)
    assert plan["route"]["printer"] == "B"
    request = dict(supplied_schedule=plan["reference"], agreed_inputs={"existing_specimen": True})
    view = dict(deepcopy(lab.view), issues=[], devices=lab.api.workcell_review.selection(None),
                size=lab.command.size, device_revision=lab.service.snapshot()["revision"])
    choice = dict(profile_id="B", station="printer_right")
    ready["A"] = True
    assert (await lab.api.preview(lab.service, lab.command))["route"]["printer"] == "A"
    if change == "selected_offline":
        ready["B"] = False
    elif change == "selected_revision":
        view["routes"][1]["task"]["revision"] += 1
    elif change == "occupied":
        monkeypatch.setattr(lab.api, "_occupied", lambda cell: ["printer_right"])

    check = lab.api.verify_workcell(lab.service, view, request, choice)
    if change == "other_available":
        await check
        assert view["supplied_schedule"]["proposal_sha256"] == plan["reference"]["proposal_sha256"]
    else:
        with pytest.raises(ValueError, match="Refresh the schedule"):
            await check
        assert "supplied_schedule" not in view
    assert not lab.cell.path.exists()
