"""Offline evidence for a held removal. An archive is never a robot return token."""
import hashlib
import json
import sqlite3
from types import SimpleNamespace as NS

import pytest

from app import platen_return as pr


@pytest.mark.parametrize("change", ["ok", "pending", "unresolved", "different_session", "different_owner",
                                    "wrong_order", "different_source", "missing_step", "held_unknown"])
def test_reconciled_transfer_before_failed_removal(tmp_path, change):
    state = NS(run_id="run", loop_count=1, current_experiment_spec={"specimen_id":"part"}, run_metadata={})
    owner, ident = pr.cr._identity(state)
    full = ["pickup:printer", "robot:rs", "utm_platen"]
    resources = full[1:]
    state.run_metadata.update(
        utm_clear_execution=dict(ident, session_id="removal"),
        manipulation_result={"session_id":"retry"},
        mtc_execution={"receipt": dict(retry_of="first", retry_approval="approval")},
        scene_retry=dict(status="verified", step="1", replacement_step="2", session="original",
                         retry_session="retry", source="first", approval="approval", operator_confirmed=True))
    rows, steps = [], []
    for i, op, status, session in [
        ("1", "transfer", "unknown", "original"), ("2", "transfer", "completed", "retry"),
        ("3", "measure", "completed", "test"), ("4", "remove", "unknown", "removal")]:
        row = dict(ident, id=i, operation=op, stage="equipment" if op=="measure" else "manipulation",
                   mode="live", resources=full if op=="transfer" else resources)
        rows.extend([dict(row, status="running"), dict(row, status=status)])
        steps.append([owner, i, op, "superseded" if i=="1" else status, session, "ended"])
    state.run_metadata["workcell"] = rows[-1]
    if change=="pending":
        steps[0][-1] = None
    if change=="unresolved":
        steps[0][3] = "unknown"
    if change=="different_session":
        steps[1][4] = "other"
    if change=="different_owner":
        steps[0][0] = "foreign"
    if change=="wrong_order":
        rows[1], rows[3] = rows[3], rows[1]
    if change=="different_source":
        state.run_metadata["scene_retry"]["source"] = "other"
    if change=="missing_step":
        steps.pop(0)
    if change=="held_unknown":
        steps[-1][3] = "completed"
    (tmp_path/"workcell.jsonl").write_text("".join(json.dumps(row)+"\n" for row in rows))
    with sqlite3.connect(tmp_path/"device_claims.sqlite3") as db:
        db.execute("CREATE TABLE cell_owners(resource,owner)")
        db.executemany("INSERT INTO cell_owners VALUES (?,?)", [(r,owner) for r in full])
        db.execute("CREATE TABLE cell_steps(owner,id,operation,status,session,ended)")
        db.executemany("INSERT INTO cell_steps VALUES (?,?,?,?,?,?)", steps)
    if change=="ok":
        assert pr.ticket(state, tmp_path, tmp_path, "test")==rows[-3]
    else:
        with pytest.raises(ValueError):
            pr.ticket(state, tmp_path, tmp_path, "test")


def test_pinned_journal_prefix_must_be_intact(tmp_path):
    path = tmp_path/"journal.jsonl"
    prior = b'{"status":"held"}\n'
    digest = hashlib.sha256(prior).hexdigest()
    path.write_bytes(prior+b'{"status":"unknown"}\n')
    assert pr._journal_prefix(path, digest)
    assert not pr._journal_prefix(path, hashlib.sha256(prior[:-1]).hexdigest())
    path.write_bytes(prior.replace(b"held", b"lost")+b'{"status":"unknown"}\n')
    assert not pr._journal_prefix(path, digest)


@pytest.mark.parametrize('change', ['ok', 'wrong_task', 'different_terminal', 'second_start', 'different_result'])
def test_failed_attempt_binds_terminal_owner_evidence(tmp_path, change):
    clear = dict(state='error', session_id='s')
    request = dict(mtc_task={'revision':2}, research={'run_id':'r'}, runtime_mode='live',
                   confirm_live_execute=True, dry_run=False)
    receipt = dict(robot_run_id="old", status="FAILED", error="view planning failed")
    old = dict(request, receipt=receipt)
    result = dict(status="failed", data=dict(utm_clear_execution=clear))
    start = dict(event='tool_started', payload=dict(tool='lerobot.manipulation.start', data=request))
    finish = dict(event='tool_result', payload=dict(tool='lerobot.manipulation.status', data=receipt))
    events = [start, finish]
    if change=='wrong_task':
        old['mtc_task'] = {'revision':3}
    if change=='different_terminal':
        finish['payload']['data'] = dict(receipt,robot_run_id='new')
    if change=='second_start':
        events.insert(1,start)
    if change=='different_result':
        result['data']['utm_clear_execution'] = dict(clear,session_id='other')
    (tmp_path/"events.jsonl").write_text("".join(json.dumps(row)+"\n" for row in events))
    (tmp_path/"result.json").write_text(json.dumps(result))
    if change=='ok':
        pr._failed_attempt(tmp_path, old, clear)
    else:
        with pytest.raises(ValueError):
            pr._failed_attempt(tmp_path, old, clear)


@pytest.mark.asyncio
async def test_failed_checkpoint_alone_grants_no_return(monkeypatch):
    bridge = pr.qd.saved_runs
    failed = dict(id="f"*32, task_id="utm-pick-auto", status="FAILED", error="view planning failed")
    state = NS(run_metadata={"mtc_clear_execution":{"receipt":dict(ok=True, **bridge.receipt(failed))}})
    calls = []

    async def inspect(method, path, target):
        assert method == "GET" and target == "physical"
        calls.append(path)
        return {"runs":[failed]} if path == "/runs" else failed

    monkeypatch.setattr(bridge, "_request", inspect)
    with pytest.raises(ValueError, match="missing paired observation returns"):
        await pr.robot_check(state, {"source":failed["id"]})
    assert calls == ["/runs", "/runs/"+failed["id"]]
