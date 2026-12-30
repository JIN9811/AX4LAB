"""Linked tasks use the original native leaves under one run, with no hardware."""
from xml.etree import ElementTree as ET

import pytest

from rebot_tasks.model import InvalidTask, from_xml, to_xml
from rebot_tasks.runs import RunController
from rebot_tasks.store import Conflict, TaskStore
from rebot_tasks.target_gateway import TargetRouter
from test_model import task
from test_runs import Runtime


def call(ident, target):
    return dict(id=ident, type="CallTask", label="Call Task",
                params={"task_id": target}, children=[])


def sequence(*children):
    return dict(id="flow", type="Sequence", label="Flow", params={}, children=list(children))


def test_repeat_nested_links_have_one_goal_and_independent_status(tmp_path):
    store, runtime = TaskStore(tmp_path), Runtime()
    store.save("demo", task(), None)
    linked = dict(task(call("inside", "demo")), id="linked")
    store.save("linked", linked, None)
    parent = dict(task(sequence(call("first", "linked"), call("second", "demo"))), id="main")
    store.save("main", parent, None)
    assert from_xml(to_xml(parent))["root"]["children"][0]["params"] == {"task_id": "linked"}
    with pytest.raises(InvalidTask):
        to_xml(parent, execution_revision=1)
    child = task()
    child["root"]["children"][0]["params"]["seconds"] = 9
    store.save("demo", child, 1)
    controller = RunController(store, runtime)
    with pytest.raises(Conflict, match="called task changed"):
        controller.start("main", 1, "simulation", expected_calls={"linked": 1, "demo": 1})
    run = controller.start("main", 1, "simulation", expected_calls={"linked": 1, "demo": 2})
    xml = ET.fromstring(runtime.args[1])
    assert [n.get("name") for n in xml[0][0]] == ["first", "second"]
    waits = xml.findall(".//RebotWait")
    assert [n.get("seconds") for n in waits] == ["9", "9"]
    assert len({n.get("name") for n in waits}) == 2
    assert [c["revision"] for c in run["calls"]] == [1, 2, 2]
    store.save("demo", task(), 2)
    runtime.accepted(True, "")
    runtime.event(dict(node_id="first", status="SUCCESS"))
    runtime.event(dict(node_id=waits[1].get("name"), status="RUNNING"))
    assert controller.current()["node_states"]["first"] == "SUCCESS"
    assert controller.current()["events"][-1]["call_node_id"] == "second"
    assert store.get("main")["task"] == parent
    assert store.get("linked")["task"] == linked
    assert len(controller.list()) == 1
    assert to_xml(controller.runs[run["id"]]["snapshot"], execution_revision=1) == runtime.args[1]


def test_unresolved_target_reports_owner_without_dispatch(tmp_path):
    store, runtime = TaskStore(tmp_path), Runtime()
    with pytest.raises(InvalidTask, match="itself"):
        store.save("demo", task(call("a", "demo")), None)
    store.save("demo", task(), None)
    store.save("parent", dict(task(call("site", "demo")), id="parent"), None)
    with pytest.raises(InvalidTask, match="Circular task call"):
        store.save("demo", task(call("a", "parent")), 1)
    store.archive("demo", 1)
    controller = RunController(store, runtime)
    for reason in ("archived", "missing"):
        with pytest.raises(InvalidTask, match=reason) as exc:
            controller.start("parent", 1, "simulation")
        assert exc.value.errors[0]["node_id"] == "site"
        assert reason in store.list()[0]["call_error"]
        if reason == "archived":
            store.delete("demo", 2)
    assert not hasattr(runtime, "args")


def test_call_preserves_plan_mode_and_transfer_metadata(tmp_path):
    store, runtime = TaskStore(tmp_path), Runtime()
    params = dict(arm="left", source="table", destination="utm_platen", operation="plan")
    child = task(dict(id="step", type="MtcTransfer", label="Transport", params=params, children=[]))
    store.save("demo", child, None)
    store.save("parent", dict(task(call("site", "demo")), id="parent"), None)
    runtime.health = lambda: dict(connected=True, ready=False, mode="planning", plan_ready=True)
    controller = RunController(store, runtime)
    run = controller.start("parent", 1, "planning")
    assert run["plan_only"]
    transfer = ET.fromstring(runtime.args[1]).find(".//MtcTransfer")
    assert transfer.attrib == dict(params, name="site", task_id="parent", revision="1")
    runtime.done("SUCCEEDED", "")
    params["operation"] = "run"
    store.save("demo", child, 1)
    assert store.list()[1]["pick_arm"] == "left"
    assert store.list()[1]["call_profile"] == [{"type": "MtcTransfer", "params": {"operation": "run"}}]


def test_isaac_receives_expanded_snapshot_only(tmp_path):
    store, writes = TaskStore(tmp_path), []
    store.save("demo", task(), None)
    saved = store.save("parent", dict(task(call("site", "demo")), id="parent"), None)

    def transport(target, method, path, body=None):
        if path == "/api/status":
            return {"backend": {"connected": True}, "active_run": None}
        if path == "/api/tasks/parent":
            return saved
        if path == "/api/tasks/parent?resolved=1":
            return {**store.execution_snapshot("parent")[0], "call_revisions": {"demo": 1}}
        assert target == "isaac" and method == "POST"
        writes.append(body)
        return dict(id="run1", task_id="parent", status="RUNNING", revision=1)

    TargetRouter(transport, tmp_path).dispatch("isaac", "POST", "/api/runs",
        dict(task_id="parent", revision=1, mode="planning", call_revisions={"demo": 1}))
    assert writes[0]["task"]["root"]["type"] == "Sequence"
    assert "call_revisions" not in writes[0] and "call_revisions" not in writes[1]
    assert saved["task"]["root"]["type"] == "CallTask"
