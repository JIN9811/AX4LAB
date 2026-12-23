"""The original task and the executed behavior tree must both match on recovery."""

from copy import deepcopy
import hashlib
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest

from app import device_capabilities, platen_return, rs_startup
from device_bridges.lerobot import saved_runs as bridge
from experiments.removal import AUTO_TASK
from agents.manipulation.decision import _digest


def fixture():
    task = dict(task_id=AUTO_TASK, revision=2, target="physical", mode="planning")
    state = NS(
        run_id="run",
        experiment_id="experiment",
        loop_count=0,
        current_experiment_spec={"specimen_id": "s", "removal": task},
        run_metadata={"rs_preparation": dict(phase="ready", run_id="run")},
    )
    proof = dict(task_id=AUTO_TASK, revision=2, task_sha256="d" * 64, xml_sha256="e" * 64)
    return state, task, proof


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change",
    ["ok", "archived", "revision", "malformed", "unnamed", "paths", "offline", "unreachable"],
)
async def test_review_captures_identity_in_existing_read(monkeypatch, change):
    from device_bridges.lerobot.providers.rebot.runtime.console.rebot_tasks import model

    _, task, _ = fixture()
    body = dict(id=AUTO_TASK, root={"type": "Sequence"})
    doc = dict(task=body, revision=2)
    if change == "archived":
        doc["archived"] = True
    if change == "revision":
        doc["revision"] = 4
    if change == "malformed":
        doc["revision"] = 2.0
    if change == "unnamed":
        body.pop("id")

    async def request(method, path, target):
        assert (method, path, target) == ("GET", "/tasks/" + AUTO_TASK, "physical")
        if change == "unreachable":
            raise bridge.HTTPException(503, "unavailable")
        return doc

    call = AsyncMock(side_effect=request)
    monkeypatch.setattr(bridge, "_request", call)

    def xml(value, *, execution_revision, require_mtc_path):
        assert value == body and execution_revision == 2 and require_mtc_path
        return "<bt/>"

    monkeypatch.setattr(model, "to_xml", xml)
    monkeypatch.setattr(bridge, "removal_paths", lambda _: change != "paths")
    index = "offline_index" if change == "offline" else "live_index"
    bound, identity = await device_capabilities._removal_candidate(
        index, [dict(id=AUTO_TASK, revision=2)]
    )
    assert call.await_count == int(change != "offline")
    if change == "ok":
        assert bound == task and identity == dict(
            task_id=AUTO_TASK,
            revision=2,
            task_sha256=_digest(body),
            xml_sha256=hashlib.sha256(b"<bt/>").hexdigest(),
        )
    elif change == "offline":
        assert bound == task and identity is None
    else:
        assert bound is identity is None


@pytest.mark.parametrize(
    "change",
    [
        "ok",
        "run",
        "experiment",
        "loop",
        "specimen",
        "task",
        "digest",
        "record",
        "stage",
        "old",
        "unreviewed",
        "version",
    ],
)
def test_scope_is_verified_against_terminal_receipt(change):
    state, task, proof = fixture()
    before = deepcopy(proof)
    prep = state.run_metadata["rs_preparation"]
    prep["removal_review"] = rs_startup.removal_review(state, task, proof, deepcopy(proof))
    record = dict(xml_sha256="e" * 64)
    if change == "run":
        state.run_id = "other"
    if change == "experiment":
        state.experiment_id = "other"
    if change == "loop":
        state.loop_count += 1
    if change == "specimen":
        state.current_experiment_spec["specimen_id"] = "other"
    if change == "task":
        task["revision"] = 3
    if change == "digest":
        prep["removal_review"]["identity"]["task_sha256"] = "0" * 63
    if change == "record":
        record["xml_sha256"] = "b" * 64
    if change == "stage":
        prep["phase"] = "checking"
    if change == "version":
        prep["removal_review"]["identity"]["revision"] = 3
    if change == "old":
        prep.pop("removal_review")
    if change == "unreviewed":
        prep.pop("removal_review")
        state.run_metadata["removal_task_sha256"] = "a" * 64
    if change == "ok":
        assert platen_return.original_task_hash(state, task, record) == proof["task_sha256"]
    else:
        with pytest.raises(ValueError):
            platen_return.original_task_hash(state, task, record)
    assert proof == before


@pytest.mark.parametrize(
    "change",
    ["unavailable", "xml", "task", "task_id", "legacy", "revision", "missing", "offline_first"],
)
def test_no_substitution_after_live_review(change):
    state, task, proof = fixture()
    observed = deepcopy(proof)
    if change == "xml":
        observed["xml_sha256"] = "a" * 64
    if change == "task":
        observed["task_sha256"] = "a" * 64
    if change == "task_id":
        observed["task_id"] = "another"
    if change == "legacy":
        observed["task_id"] = "clear_utm_to_disposal"
    if change == "revision":
        observed["revision"] = 7
    if change == "missing":
        observed.pop("xml_sha256")
    if change == "unavailable":
        observed = None
    if change == "offline_first":
        review = rs_startup.removal_review(state, task, None, observed)
        assert review["identity"] == observed
        return
    with pytest.raises(rs_startup.PreparationError):
        rs_startup.removal_review(state, task, proof, observed)


@pytest.mark.asyncio
@pytest.mark.parametrize("changed", ["none", "before", "during", "no_identity"])
async def test_actual_startup_carries_review_from_device_inspection(monkeypatch, changed):
    from app import main, workcell_review as wc
    from orchestrator.state import Mode
    from experiments.device_selection import RS

    state, task, proof = fixture()
    state.mode = Mode.LIVE
    state.is_paused = state.emergency_stop_requested = state.stop_requested = (
        state.safe_stop_requested
    ) = False
    state.run_metadata = {}
    lane = dict(
        task=dict(
            task_id="printer-scale-utm-right", revision=13, target="physical", mode="planning"
        ),
        station="printer_right",
        printer="450",
    )
    spec = state.current_experiment_spec
    spec.update(fabrication_route=lane, mtc_task=lane["task"], specimen_size_mm=[50] * 3)
    inputs = dict(
        schedule=dict(limit=1, width=1, routes=[lane], removal=task),
        mtc_task=lane["task"],
        size=[50] * 3,
        removal_identity=proof,
        experiment_devices=dict(robot=RS),
        cas_scale=dict(session_id="scale-session"),
        device_revision="devices",
    )
    snap = dict(revision="devices", roles=dict(robot=dict(policy_matches=True)))
    owner = NS(
        _state=state,
        _paths=NS(memory_root=None),
        _is_planning_test_spec=lambda _: False,
        _active_safety_sources=lambda: [],
        _active_graph_config=lambda: NS(stage_dispatch={}),
        _execution_context_for_owner=lambda *args: NS(),
    )
    # Keep Starlette's registered service intact when the fixture is undone.
    monkeypatch.setattr(main.app.state.experiment_devices, "snapshot", lambda: snap)
    monkeypatch.setattr(wc, "selection", lambda root: dict(robot=RS))
    monkeypatch.setattr(wc, "requirements", lambda owner: (True, False))
    monkeypatch.setattr(wc, "scale_binding", lambda _: inputs["cas_scale"])
    monkeypatch.setattr(wc, "run_inputs", lambda _: inputs)
    calls = []

    async def capabilities(service, snapshot):
        calls.append("inspect")
        pin = deepcopy(proof)
        if changed == "before" or (changed == "during" and len(calls) > 1):
            pin.update(xml_sha256="c" * 64)
        return dict(
            transfer=dict(routes=[lane]),
            inventory="live_index",
            workcell=dict(reasons=[]),
            clearance=dict(task=task, identity=None if changed == "no_identity" else pin),
        )

    async def ready(s, ctx, task, *, approved, guard):
        guard()
        calls.append("readiness")
        state.run_metadata["rs_preparation"] = dict(phase="checking", run_id=s.run_id)

    check = AsyncMock()
    monkeypatch.setattr(bridge, "_check_pickup_task", check)
    monkeypatch.setattr(rs_startup, "ensure_ready", ready)
    monkeypatch.setattr(device_capabilities, "review", capabilities)
    if changed == "none":
        await rs_startup.before_fabrication(owner, spec)
        assert calls == ["inspect", "readiness", "inspect"] and check.await_count == 1
        assert platen_return.original_task_hash(state, task, dict(xml_sha256="e" * 64)) == "d" * 64
    else:
        with pytest.raises(rs_startup.PreparationError):
            await rs_startup.before_fabrication(owner, spec)
        assert state.run_metadata["rs_preparation"]["phase"] == "blocked" and check.await_count == 0
        assert ("readiness" in calls) == (changed == "during")


def test_unrelated_or_overflow_tasks_do_not_hide_live_routes(tmp_path):
    import json
    row = dict(id=AUTO_TASK, revision=2)
    others = [dict(id=f"other-{i}", revision=1) for i in range(300)]
    index = device_capabilities._index([*others, None, {}, row, others[2], dict(id="bad", revision=False)])
    assert row in index and len(index) == 300 and others[2] not in index
    assert device_capabilities._index([row, dict(row, revision=1)]) == []
    (tmp_path/"bad.json").write_text("{")
    (tmp_path/"link.json").symlink_to(tmp_path/"valid.json")
    (tmp_path/"valid.json").write_text(json.dumps(dict(task=dict(id=AUTO_TASK), revision=2)))
    assert list(device_capabilities._saved_rows(tmp_path)) == [row]
