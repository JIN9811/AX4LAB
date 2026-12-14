from concurrent.futures import ThreadPoolExecutor
import pytest

from mcp_tools.tool_registry import ToolRegistry

A = dict(profile_id="a", enabled=True, verified=True, protocol="bambu_lan_v1", station="bench",
         resource="p:a", priority=10, revision=1, ready=True, age_sec=1, material="PLA",
         volume=[100, 110, 120], nozzle_diameter_mm=0.4, preset="pla", supports=False)
B = dict(A, profile_id="b", resource="p:b")
NEEDS = dict(station="bench", size=[90, 90, 90], material="PLA", nozzle_diameter_mm=0.4, preset="pla")
AUTO = dict(policy="auto", allowed_profile_ids=["a", "b"])
ACTION = dict(run_id="r", cycle=1, specimen_id="s", stage="spc", operation="print", attempt=1, digest="ab")
BINDING = dict(printer_profile_id="a", resource="p:a", station="bench", revision=1, protocol="bambu_lan_v1")


def test_auto_is_stable():
    from experiments.device_assignment import resolve
    assert resolve(AUTO, [B, A], NEEDS)["printer_profile_id"] == "a"
    assert resolve(AUTO, [dict(B, priority=1), A], NEEDS)["printer_profile_id"] == "b"
    assert resolve(AUTO, [dict(A, claimed=True), B], NEEDS)["printer_profile_id"] == "b"
    assert resolve(AUTO, [A], dict(NEEDS, requires_support=True))["status"] == "waiting"


@pytest.mark.parametrize("changes", [dict(age_sec=16), dict(station="other"), dict(volume=[90, 85, 100]),
    dict(verified=False), dict(enabled=False), dict(material="TPU"), dict(nozzle_diameter_mm=0.6),
    dict(protocol="simulator"), dict(preset="fast"), dict(ready=False), dict(age_sec=float("nan"))])
def test_fixed_is_exact(changes):
    from experiments.device_assignment import resolve
    assert resolve(dict(policy="fixed", active_profile_id="a"), [dict(A, **changes), B], NEEDS)["status"] == "waiting"


def test_duplicate_intent(tmp_path):
    from experiments.resource_claims import ClaimStore
    def claim(n):
        return ClaimStore(tmp_path).reserve(ACTION, BINDING)["dispatch"]
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(claim, range(2))) == [False, True]
    store = ClaimStore(tmp_path)
    assert not store.reserve(ACTION, dict(BINDING, resource="p:b"))["dispatch"]
    assert not store.reserve(dict(ACTION, run_id="other"), BINDING)["dispatch"]
    store.record(ACTION, {"task_id": "78", "password": "hidden"})
    replay = store.reserve(ACTION, BINDING)
    assert replay["task_id"] == "78" and "hidden" not in str(replay) and not replay["dispatch"]


def test_clearance_is_separate(tmp_path):
    from experiments.resource_claims import ClaimStore
    store = ClaimStore(tmp_path)
    store.reserve(ACTION, BINDING)
    store.record(ACTION, {"task_id": "78"})
    evidence = dict(resource="p:a", task_id="78", terminal=True)
    assert not store.reconcile(ACTION, dict(evidence, resource="p:b", cleared=True))["station_released"]
    assert not store.reconcile(ACTION, evidence)["station_released"]
    assert store.busy("p:a")
    assert store.reconcile(ACTION, dict(evidence, cleared=True))["station_released"]
    assert not store.busy("p:a")
    assert not store.reserve(ACTION, BINDING)["dispatch"]


def test_dynamic_queue():
    registry = ToolRegistry()
    registry.register("print", lambda _: {"ok": True}, device=lambda p: "printer:" + p["key"])
    assert registry.call("print", {"key": "b"})["job_id"].startswith("job-printer-b-")
