"""Read an uninterrupted Live QM trial. No decisions or device commands here."""
from pathlib import Path, PureWindowsPath

from agents.equipment.qm100t_cycle import ORDER
from app import compression_recovery as cr
from app.compression_recovery import read, require
from utils.equipment_runtime_service import EquipmentRuntimeService
from utils.equipment_skill_runtime import canonical_sha256
from utils.utm_clear_cycle import matches


def measurement(state, run, memory, workflow, *, reviewed=False):
    """Match the active fixture, archived transfer and measure, including a superseded review."""
    key, _ = cr._identity(state)
    m = state.run_metadata
    rows = [r for line in (run / "workcell.jsonl").read_text().splitlines()
            if matches(state, r := cr.json.loads(line))]
    physical = [r for r in rows if r["operation"] in ("transfer", "measure", "remove")]
    expected = [("transfer", "completed"), ("measure", "unknown")]
    if reviewed:
        expected.append(("measure", "completed"))
    require(rows[-1] == m["workcell"] and not m.get("mtc_clear_execution") and not m.get("fixture_release")
            and [(r["operation"], r["status"]) for r in physical]
            == [(op, status) for op, end in expected for status in ("running", end)]
            and all(a["id"] == b["id"] and a["resources"] == b["resources"]
                    for a, b in zip(physical[::2], physical[1::2])), "changed workcell history")
    with cr.Workcell(memory).transaction() as db:
        held = sorted(row[0] for row in db.execute("SELECT resource FROM cell_owners WHERE owner=?", (key,)))
        steps = [tuple(row) for row in db.execute(
            "SELECT id,operation,status,session FROM cell_steps WHERE owner=? ORDER BY rowid", (key,))]
    transfer = m["mtc_execution"]
    require(transfer["status"] == transfer["receipt"]["status"] == "SUCCEEDED"
            and transfer["robot_run_id"] == transfer["receipt"]["robot_run_id"]
            and transfer["confirm_live_execute"] is True and transfer["dry_run"] is False
            and transfer["receipt"]["plan_only"] is False
            and steps[0][3] and steps[0][:3] == (physical[0]["id"], "transfer", "completed")
            and steps[1:] == [(r["id"], "measure", "superseded" if reviewed and r["status"] == "unknown"
                               else r["status"], workflow) for r in physical[3::2]]
            and "utm_platen" in held and held == physical[0]["resources"]
            and all([h for h in held if not h.startswith("pickup:")] == r["resources"] for r in physical[2:]),
            "changed physical owner or pending operation")
    return held, physical[3::2]


def attempt_for(run, state, ticket):
    agent = run / f"runtime/loops/loop-{state.loop_count+1:06d}/equipment_agent"
    path = run / ticket["manifest"]
    require(path.name == "manifest.json" and path.resolve() == path and path.parent.parent == agent
            and path.parent.name.startswith("attempt-") and path.parent == max(agent.glob("attempt-*")),
            "not the last Equipment attempt")
    manifest = read(path)
    require(manifest["execution_id"] == ticket["execution_id"] and manifest["manifest_path"] == ticket["manifest"]
            and manifest["run_id"] == state.run_id and manifest["loop_index"] == state.loop_count
            and manifest["experiment_id"] == state.experiment_id
            and manifest["specimen_id"] == state.current_experiment_spec["specimen_id"]
            and manifest["agent"] == "equipment_agent" and manifest["runtime_mode"] == "live"
            and not manifest["pending_tools"] and not manifest["archive_errors"], "changed attempt")
    return path.parent


def receipts(state, memory, attempt, workflow, execution, export, last):
    """Tie the procedure to parameter-bound, exactly-once dispatch receipts and original export."""
    trial = state.current_experiment_spec["qm100t_trial"]
    values = cr.trial_values(trial["parameters"], trial["test_no"])
    profile = trial["profile_id"]
    specimen = state.current_experiment_spec["specimen_id"]
    rows = [(r["event"], r["payload"]["tool"], r["payload"]["data"])
            for line in (attempt / "events.jsonl").read_text().splitlines()
            if (r := cr.json.loads(line))["event"] in ("tool_started", "tool_result")]
    start, finish = rows[::2], rows[1::2]
    run = "equipment.pyautogui.run"
    collect = "equipment.pyautogui.collect_qm_raw_csv"
    screen = "equipment.pyautogui.screenshot"
    commands = [run] * (len(ORDER) - 1) + [collect, run, screen]
    require([r[1] for r in start] == commands == [r[1] for r in finish]
            and all(r[0] == "tool_started" for r in start)
            and all(e == "tool_result" and r["ok"] is True and r["mode"] == "live"
                    for e, _, r in finish), "incomplete QM command history")
    worker = start[0][2]["bridge_id"]
    url = finish[0][2]["bridge_url"]
    require(worker and url and all(r["bridge_url"] == url for _, _, r in finish), "different worker")
    store = EquipmentRuntimeService(memory / "equipment_runtime")
    expected = []
    for index, key in enumerate(ORDER):
        j = index if index < len(ORDER) - 1 else index + 1
        req, res = start[j][2], finish[j][2]
        skill = store.get(req["equipment_skill_execution_id"])
        dispatch, _ = store.claim_dispatch(run_id=state.run_id, specimen_id=specimen, sequence_id="qm-cycle-"+key,
            profile_id=profile, mode="live", command=dict(program_id=key, trial=canonical_sha256(trial)), lookup_only=True)
        require(dispatch is not None and dispatch["lifecycle"] == skill["lifecycle"] == "COMPLETED"
                and skill["identity"] == dict(run_id=state.run_id, experiment_id=state.experiment_id,
                    specimen_id=specimen, sequence_id=f"{execution['flow_execution_id']}-{key}-{index}")
                and skill["worker"]["worker_id"] == req["bridge_id"] == worker
                and skill["mode"] == req["runtime_mode"] == "live" and req["workflow_execution_id"] == workflow
                and matches(state, req) and req["runtime_values"] == values and req["experiment_id"] == state.experiment_id
                and req["equipment_profile_id"] == skill["profile_id"] == profile
                and req["program_id"] == res["program_id"] == key+"_"+skill["execution_ref"]["version"].replace(".", "_")+"_segment_001"
                and req["sequence_id"] == res["sequence_id"] == skill["execution_id"]+"-segment-001"
                and res["status"] == "completed", "unverified QM step "+key)
        done = dispatch["completion"]
        require(done["status"] == "skill_step_complete" and done["experiment_id"] == state.experiment_id
                and done["test_no"] == values["test_no"] and done["sample_no"] == values["sample_no"],
                "changed dispatch identity")
        expected.extend([canonical_sha256(skill), canonical_sha256(dispatch)])
    data = finish[-3][2]
    raw = data["data_integrity"]
    identity = dict(test_no=values["test_no"], sample_no=values["sample_no"])
    name = "Compression_{test_no}_{sample_no}.csv".format(**identity)
    require(last == dispatch and data["status"] == "data_ready" and data["identity"] == identity
            and data["run_id"] == state.run_id and data["specimen_id"] == specimen
            and raw["sha256"] == raw["remote_sha256"] == export["sha256"]
            and raw["size_bytes"] == Path(export["path"]).stat().st_size
            and PureWindowsPath(raw["windows_path"]).name == name and finish[-1][2]["status"] == "captured",
            "changed original file or last screen")
    return dict(worker=worker, bridge_url=url, receipts=expected,
                found=dict(identity=identity, file=dict(name=name, size_bytes=raw["size_bytes"])))


def registered_flow(state):
    from agents.equipment.agent import LabEquipmentAgent
    from utils.equipment_skill_flow import EquipmentSkillFlowStore
    trial = state.current_experiment_spec["qm100t_trial"]
    return EquipmentSkillFlowStore(LabEquipmentAgent._SKILL_FLOW_PATH).get(trial["profile_id"])


def completed_measurement(state, run, memory, workflow):
    """A completed measurement may follow reconciled transfers, never a removal.

    Match *all* physical starts/ends against both journals. An unknown transfer
    only counts when superseded by the same owner's completed transfer.
    """
    from contextlib import closing
    import sqlite3

    key, _ = cr._identity(state)
    m = state.run_metadata
    rows = [r for line in (run / "workcell.jsonl").read_text().splitlines()
            if matches(state, r := cr.json.loads(line))]
    physical = [r for r in rows if r["operation"] in ("transfer", "measure", "remove")]
    ends = physical[1::2]
    require(len(physical) >= 4 and len(physical) % 2 == 0 and rows[-1] == m["workcell"]
            and rows[-2] == physical[-1] and not m.get("mtc_clear_execution") and not m.get("fixture_release")
            and all(a["status"] == "running" and a["id"] == b["id"] and a["operation"] == b["operation"]
                    and a["resources"] == b["resources"] for a, b in zip(physical[::2], ends))
            and [(r["operation"], r["status"]) for r in ends]
            == [("transfer", "unknown")] * (len(ends) - 2) + [("transfer", "completed"), ("measure", "completed")],
            "requires a completed transfer and test with no removal")
    with closing(sqlite3.connect(cr.Workcell(memory).path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        held = sorted(r[0] for r in db.execute("SELECT resource FROM cell_owners WHERE owner=?", (key,)))
        steps = list(db.execute("SELECT id,operation,status,session FROM cell_steps WHERE owner=? "
                                "ORDER BY rowid", (key,)))
    transfer = m["mtc_execution"]
    require(transfer["status"] == transfer["receipt"]["status"] == "SUCCEEDED"
            and transfer["robot_run_id"] == transfer["receipt"]["robot_run_id"]
            and transfer["confirm_live_execute"] is True and transfer["dry_run"] is False
            and transfer["receipt"]["plan_only"] is False
            and len(steps) == len(ends) and all(row[3] for row in steps)
            and all(row[:3] == (r["id"], r["operation"], "superseded" if r["status"] == "unknown" else "completed")
                    for row, r in zip(steps, ends))
            and steps[-2][3] == m["manipulation_result"]["session_id"] and steps[-1][3] == workflow
            and "utm_platen" in held and all(r["resources"] == held for r in ends[:-1])
            and [h for h in held if not h.startswith("pickup:")] == ends[-1]["resources"],
            "changed measurement or workcell ownership")
    return held, ends[-1]
