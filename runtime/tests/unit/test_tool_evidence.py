"""Show only attributable evidence of model decisions, never function arguments."""

from copy import deepcopy
import json
from pathlib import Path
import pytest

from app.tool_evidence import read

RID = "20261222_030139_KST_Experiment_abcdef01"


def write(root, agent="design_agent", cycle=1, index=1, events=(), **overrides):
    path = Path(f"runtime/loops/loop-{cycle:06d}/{agent}/attempt-{index:06d}")
    m = dict(
        schema="atr.agent_artifact_execution.v1",
        run_id=RID,
        agent=agent,
        manifest_path=f"{path}/manifest.json",
        events_path=f"{path}/events.jsonl",
        runtime_mode="live",
        loop_index=cycle - 1,
        loop_number=cycle,
        attempt_index=index,
        execution_id=(str(index) * 32)[:32],
        status="completed",
        archive_status="complete",
    )
    m.update(overrides)
    dest = root / RID / path
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "manifest.json").write_text(json.dumps(m))
    (dest / "events.jsonl").write_bytes(b"".join(json.dumps(e).encode() + b"\n" for e in events))
    return dest


def call(name="inspect_candidate", key="hidden-call-id"):
    return dict(
        event="decision_response",
        payload=dict(
            data=dict(
                tool_call_id=key,
                response=json.dumps(
                    dict(
                        type="function",
                        id=key,
                        function=dict(name=name, arguments=json.dumps({"raw": "private fields"})),
                    )
                ),
            )
        ),
    )


def tool(name):
    return dict(event="tool_started", payload=dict(tool=name, data={"raw": "sensitive"}))


def decision():
    return dict(
        event="decision_result",
        payload=dict(
            data=dict(
                schema="equipment_decision.v1",
                owner="equipment_agent",
                run_id=RID,
                loop_id=0,
                llm_used=True,
                phase="select",
                status="accepted",
                scope_valid=True,
                response_attempts=[
                    dict(status="parsed", attempt=1, sha256="0" * 64, finish_reason="tool_calls")
                ],
            )
        ),
    )


def test_function_choices_and_provider_finishes_are_not_device_execution_counts(tmp_path):
    d = call()
    write(
        tmp_path,
        events=[
            d,
            d,
            dict(d, event="evidence_result"),
            call("accept_candidate", "distinct"),
            tool("lerobot.manipulation.status"),
            tool("printer.prepare"),
        ],
    )
    eqp = decision()
    write(tmp_path, "equipment_agent", index=2, events=[eqp, eqp])
    write(tmp_path, cycle=2, index=3, events=[call()], archive_status="incomplete")
    v = read(tmp_path, RID)
    assert v["native_responses"] == 4 and v["runtime_calls"] == 2 and v["status_queries"] == 1
    assert v["commands_confirmed"] is False and v["incomplete_archives"] == 1
    assert v["functions"] == 3 and v["provider_finishes"] == 1
    assert v["owners"]["design"]["functions"] == 3
    assert v["owners"]["equipment"]["provider_finishes"] == 1
    assert v["owners"]["design"]["actions"] == dict(inspect_candidate=2, accept_candidate=1)
    assert v["cycles"]["0"]["native_responses"] == 3 and v["cycles"]["1"]["native_responses"] == 1
    assert v["cycles"]["0"]["runtime_calls"] == 2
    assert not any(
        x in json.dumps(v)
        for x in (
            "private fields",
            "sensitive",
            "hidden-call-id",
            str(tmp_path),
            "events.jsonl",
            "0" * 64,
        )
    )


def test_replaced_logs_partial_lines_split_scope_and_opaque_responses(tmp_path):
    c = call()
    c["payload"]["data"]["tool_call_id"] = "bad"
    pending = write(
        tmp_path,
        events=[
            tool("printer.prepare"),
            c,
            {"event": "decision_result", "payload": {"data": {"llm_used": True}}},
        ],
    )
    file = pending / "events.jsonl"
    assert read(tmp_path, RID)["native_responses"] == 0
    with file.open("ab") as out:
        out.write(b"{invalid}\n")
        out.write(json.dumps(call()).encode())
    result = read(tmp_path, RID)
    assert result["partial"] and result["native_responses"] == 0 and result["runtime_calls"] == 1
    with file.open("ab") as out:
        out.write(b"\n")
    assert read(tmp_path, RID)["native_responses"] == 1
    file.write_text(json.dumps(tool("device.health")) + "\n")
    result = read(tmp_path, RID)
    assert (
        result["native_responses"] == 0 and result["runtime_calls"] == 1 and not result["partial"]
    )
    receipt = decision()
    for i, change in enumerate(
        [dict(owner="vision_agent"), dict(loop_id=1), dict(run_id="wrong"), dict(llm_used=False)], 2
    ):
        event = deepcopy(receipt)
        event["payload"]["data"].update(change)
        write(tmp_path, "equipment_agent", index=i, events=[event])
    assert read(tmp_path, RID)["provider_finishes"] == 0


@pytest.mark.parametrize(
    "field,value",
    [
        ("run_id", "other"),
        ("attempt_index", 99),
        ("loop_number", 2),
        ("loop_index", True),
        ("manifest_path", "elsewhere"),
        ("agent", "equipment_agent"),
        ("events_path", "../private"),
    ],
)
def test_ignores_detached_manifest(tmp_path, field, value):
    dest = write(tmp_path, events=[call()])
    manifest = dest / "manifest.json"
    m = json.loads(manifest.read_text())
    m[field] = value
    manifest.write_text(json.dumps(m))
    result = read(tmp_path, RID)
    assert result["partial"] and not result["native_responses"]


def test_rejects_alias_and_path_traversal(tmp_path):
    dest = write(tmp_path, events=[call()])
    log = dest / "events.jsonl"
    secret = tmp_path / "foreign.jsonl"
    log.rename(secret)
    log.symlink_to(secret)
    result = read(tmp_path, RID)
    assert result["partial"] and not result["native_responses"]
    for rid in ("../other", "../" + RID, "x/y", "missing"):
        with pytest.raises((ValueError, FileNotFoundError)):
            read(tmp_path, rid)
