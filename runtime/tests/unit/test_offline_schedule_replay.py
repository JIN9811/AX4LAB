"""Offline admission uses backend checkpoint identities and never invokes a handler."""
from copy import deepcopy
import importlib.util
import json

import pytest

from experiments.disconnected_lab.contracts import digest


def replay(header, events, cursor=None):
    name = "experiments.disconnected_lab.schedule_replay"
    assert importlib.util.find_spec(name), "Offline scheduler replay entry point is missing"
    from experiments.disconnected_lab.schedule_replay import replay_trace
    limits = {k: header[k] for k in ("budget_units", "cost_units")}
    return list(replay_trace(header["capture"], limits, iter(events), resume=cursor))


@pytest.fixture
def archive():
    actions = ["x2d.prepare", "b601.transfer", "cas.mass", "qm100te.compression"]
    steps = [{"id": "s" + str(i), "action": a, "after": ["s" + str(i-1)] if i else []}
             for i, a in enumerate(actions)]
    plan = {"schema": "ax4lab.disconnected_lab.v1", "run_id": "fixture-run", "cycle": 1,
            "specimen_id": "fixture-tire", "goal": "Measure the synthetic specimen", "evidence": "synthetic",
            "plan_source": "submitted_fixture", "transport": "recording_only", "route": {"steps": steps[::-1]}}
    approved = digest(plan)
    receipts = {}
    hashes = {}
    for step in steps:
        node = step["id"]
        receipt = {"run_id": plan["run_id"], "specimen_id": plan["specimen_id"], "cycle": 1,
                   "stage": node, "action": step["action"], "source": "synthetic_rehearsal",
                   "approved_digest": approved, "parent_sha256": hashes.get(next(iter(step["after"]), "")),
                   "data": {"fixture": True}}
        receipts[node] = receipt
        hashes[node] = digest(receipt)
    header = {"plan": plan, "receipts": receipts,
              "budget_units": 10, "cost_units": dict(zip(hashes, [2, 3, 1, 4]))}

    def at(seq, node, count=0, *, status="running", available=True, inflight=None):
        completed = dict(list(hashes.items())[:count])
        return {"seq": seq, "run_id": plan["run_id"], "node_id": node,
                "available_actions": [actions[int(node[1:])]] if available and node else [],
                "checkpoint": {"digest": approved, "approved": None if status == "awaiting_approval" else approved,
                               "status": status, "order": list(completed), "completed": completed, "inflight": inflight}}
    header["capture"] = recorded(header, at)
    return header, at


def test_fixture_fifo_only_consumes_eligible_nodes_and_reconnects(archive):
    header, at = archive
    events = [at(1, "s0", status="awaiting_approval"), at(2, "s1"), at(3, "s0", available=False),
              at(4, "s0"), at(5, "s0"), at(6, "s1"), at(7, "s1", 1), at(8, "s2", 2, status="waiting_mass"),
              at(9, "s2", 2), at(10, "s3", 3), at(11, None, 4, status="complete")]
    expected = ["approval_required", "dependency_pending", "resource_unavailable", "selected",
                "already_selected", "dependency_pending", "selected", "waiting_mass", "selected",
                "selected", "complete"]
    rows = replay(header, events)
    assert [r["reason"] for r in rows] == expected
    assert [r["node_id"] for r in rows if r["reason"] == "selected"] == ["s0", "s1", "s2", "s3"]
    assert rows[-1]["remaining_units"] == 0
    for i, row in enumerate(rows):
        assert replay(header, events, row["cursor"]) == rows[i+1:]
    assert replay(header, events[:4] + [events[3]] + events[4:]) == rows


def test_cost_and_completed_work_are_counted_once_even_on_late_attach(archive):
    header, at = archive
    header["budget_units"] = 8
    rows = replay(header, [at(1, "s2", 2), at(2, "s2", 2), at(3, "s3", 3)])
    assert [r["reason"] for r in rows] == ["selected", "already_selected", "budget_exhausted"]
    assert [r["remaining_units"] for r in rows] == [2, 2, 2]


def test_unknown_claim_stays_held(archive):
    header, at = archive
    rows = replay(header, [at(1, "s0", inflight="s0"), at(2, "s0")])
    assert [r["reason"] for r in rows] == ["reconciliation_required"] * 2


@pytest.mark.parametrize("change", ["stale", "wrong_run", "nonfixture", "route", "wrong_parent", "spoofed_stage",
                                    "receipt_hash", "receipt_run", "rewind", "conflict", "gap", "bad_budget",
                                    "negative_cost", "missing_cost", "resource_typo", "incomplete", "unknown_status"])
def test_inconsistent_fixture_fails_closed(archive, change):
    header, at = archive
    events = [at(1, "s0"), at(2, "s1", 1)]
    if change == "stale": events[1]["checkpoint"]["digest"] = "f" * 64
    if change == "wrong_run": events[0]["run_id"] = "other"
    if change == "nonfixture": header["plan"]["transport"] = "live"
    if change == "route": header["plan"]["route"]["steps"][0]["after"] = []
    if change in {"wrong_parent", "spoofed_stage", "receipt_run", "receipt_hash"}:
        key, value = {"wrong_parent": ("parent_sha256", "bad"), "spoofed_stage": ("stage", "s2"),
                      "receipt_run": ("run_id", "other"), "receipt_hash": ("data", {"bad": True})}[change]
        header["receipts"]["s0"][key] = value
        if change != "receipt_hash":
            events[-1]["checkpoint"]["completed"]["s0"] = digest(header["receipts"]["s0"])
    if change == "rewind": events.append(at(3, "s0"))
    if change == "conflict": events[1]["seq"] = 1
    if change == "gap": events[1]["seq"] = 3
    if change == "bad_budget": header["budget_units"] = True
    if change == "negative_cost": header["cost_units"]["s1"] = -1
    if change == "missing_cost": del header["cost_units"]["s2"]
    if change == "resource_typo": events[1]["available_actions"] = ["unregistered"]
    if change == "incomplete": events[1]["checkpoint"]["status"] = "complete"
    if change == "unknown_status": events[1]["checkpoint"]["status"] = "maybe"
    with pytest.raises(ValueError):
        replay(header, events)


def test_resume_rejects_changed_prefix_or_missing_cursor(archive):
    header, at = archive
    events = [at(1, "s0"), at(2, "s1", 1)]
    cursor = replay(header, events)[1]["cursor"]
    changed = deepcopy(events)
    changed[0]["available_actions"] = []
    for trace in [changed, events[:1]]:
        with pytest.raises(ValueError, match="cursor"):
            replay(header, trace, cursor)


def recorded(header, at):
    finish = at(5, None, 4, status="complete")["checkpoint"]
    finish["plan"] = header["plan"]
    review = at(1, None, status="awaiting_approval")["checkpoint"]
    review["plan"] = header["plan"]
    return {"review": review, "result": finish, "stages": list(header["receipts"].values()),
            "trace": [{"node_id": n, "artifact_id": h} for n, h in finish["completed"].items()]}


@pytest.mark.parametrize("defect", [None, "missing_approval", "stale_review", "event_ref", "missing_row", "duplicate_row"])
def test_command_line_reads_backend_capture_and_rejects_unlinked_evidence(archive, tmp_path, capsys, monkeypatch, defect):
    from experiments.disconnected_lab import schedule_replay as module
    header, at = archive
    capture = recorded(header, at)
    if defect == "missing_approval": capture["result"]["approved"] = None
    if defect == "stale_review": capture["review"]["digest"] = "a" * 64
    if defect == "event_ref": capture["trace"][0]["artifact_id"] = "e" * 64
    if defect == "missing_row": capture["stages"].pop()
    if defect == "duplicate_row": capture["stages"].append(capture["stages"][0])
    path = tmp_path / "capture.json"
    path.write_text(json.dumps(capture))
    scenario = tmp_path / "scenario.jsonl"
    scenario.write_text("\n".join(json.dumps(row) for row in [
        {"budget_units": 10, "cost_units": header["cost_units"]}, at(1, "s0"), at(2, "s1", 1)]))
    monkeypatch.setattr("sys.argv", ["schedule_replay", str(path), str(scenario)])
    if defect:
        with pytest.raises(SystemExit) as error:
            module.main()
        assert error.value.code == 2 and not capsys.readouterr().out
    else:
        module.main()
        assert [json.loads(line)["reason"] for line in capsys.readouterr().out.splitlines()] == ["selected", "selected"]


def test_captured_receipts_are_hashed_once_across_wakeups(archive, monkeypatch):
    from experiments.disconnected_lab import schedule_replay as module
    header, at = archive
    hashed = []
    original = module.digest

    def count(value):
        if isinstance(value, dict) and "parent_sha256" in value:
            hashed.append(value["stage"])
        return original(value)

    monkeypatch.setattr(module, "digest", count)
    rows = replay(header, [at(i, "s3", 3) for i in range(1, 51)])
    assert len(rows) == 50
    assert hashed == ["s0", "s1", "s2", "s3"]


def test_terminal_mass_hold_cannot_be_cleared_by_fixture_availability(archive):
    header, at = archive
    capture = header["capture"]
    terminal = at(10, "s2", 2, status="waiting_mass")["checkpoint"]
    capture["result"] = {**terminal, "plan": header["plan"]}
    capture["trace"] = capture["trace"][:2]
    capture["stages"] = capture["stages"][:2]
    rows = replay(header, [at(1, "s1", 1), at(2, "s2", 2)])
    assert [row["reason"] for row in rows] == ["selected", "waiting_mass"]


def test_pending_backend_approval_cannot_be_supplied_by_scenario(archive):
    header, at = archive
    capture = header["capture"]
    capture["result"] = capture["review"]
    capture.update(trace=[], stages=[])
    assert replay(header, [at(1, "s0")])[0]["reason"] == "approval_required"


def test_counterfactual_budget_reports_unaffordable_recorded_completion(archive):
    header, at = archive
    header["budget_units"] = 8
    rows = replay(header, [at(1, "s3", 3), at(2, None, 4, status="complete")])
    assert [(r["reason"], r["remaining_units"]) for r in rows] == [
        ("budget_exhausted", 2), ("recorded_cost_exceeds_budget", -2)]


def test_new_checkpoint_accepts_only_registered_positive_attempts(archive):
    header, at = archive
    event = at(1, "s0")
    event["checkpoint"]["attempts"] = {}
    assert replay(header, [event])[0]["reason"] == "selected"
    for invalid in ({"other": 1}, {"s0": 0}, {"s0": True}):
        event["checkpoint"]["attempts"] = invalid
        with pytest.raises(ValueError):
            replay(header, [event])


def test_final_attempt_requires_matching_sealed_receipt(archive):
    header, at = archive
    final = header["capture"]["result"]
    final["attempts"] = {node: 1 for node in final["order"]}
    with pytest.raises(ValueError, match="receipt.*attempt"):
        replay(header, [at(1, "s0")])
