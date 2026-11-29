"""Offline cache fixtures; this suite never opens a port, an MQTT client or a broker."""
import json
import threading
from types import SimpleNamespace

import pytest

from agents.core.orchestrator.capabilities import availability_view
from app import route_equipment as route
from device_bridges.printer_fleet import monitoring
from device_bridges.serial_communication.service import SerialService
from device_bridges.serial_communication.transport import open_transport


def bomb(*args, **kwargs):
    pytest.fail("A planning projection attempted to probe, refresh or write.")


def environment(mode, serial=None):
    state = SimpleNamespace(mode=SimpleNamespace(value=mode), run_id="run-A", loop_count=3,
                            current_experiment_spec={"specimen_id":"S1"}, run_metadata={},
                            device_health={"printer": "ready", "robot": "ready", "utm": "ready"})
    deps = SimpleNamespace(agent_registry=SimpleNamespace(active_names=lambda: ["equipment_agent"]),
                           agent_context=SimpleNamespace(tools=SimpleNamespace(resource=lambda key: lambda: serial)))
    return SimpleNamespace(_state=state, _deps=deps), {
        "graphs": [{"stages": {"equipment": {"owner": "equipment_agent"}}}], "owner_reports": {}}


@pytest.fixture
def serial_owner(monkeypatch):
    p = {"id":"fixture-profile", "revision":3, "module_id":"cas_mwii_plus", "settings":{"stale_after_s":5}}
    session = SimpleNamespace(id="fixture-session", profile=p, cv=threading.RLock(), state="connected",
                              transport_closed=False, stop=threading.Event(),
                              descriptor={"id":"cas_mwii_plus","channels":[{"key":"weight"}],"capabilities":["read","polling"]},
                              measurement={"received_at":100., "valid":True,"values":{"weight":12.5},
                                           "raw_text":"untrusted", "units":{"weight":"g"}})
    owner = object.__new__(SerialService)
    owner.sessions = {p["id"]:session}
    owner.store, owner.lock = SimpleNamespace(list=lambda:[p.copy()]), threading.RLock()
    owner.transport_factory = open_transport
    monkeypatch.setattr("device_bridges.serial_communication.service.time.time",lambda:101.)
    monkeypatch.setattr(route, "balance_binding",lambda c, m:{"binding":"cas_mwii_plus"})
    for name in ("ports","connect","read","disconnect","shutdown","polling_start"):
        monkeypatch.setattr(owner,name,bomb,raising=False)
    return owner,session


def test_real_contract_cached_serial_only(monkeypatch, serial_owner):
    owner,session=serial_owner
    c, ctx=environment("live",owner)
    evidence=route.equipment_for_planning(c,ctx)
    row=next(r for r in evidence["devices"] if r["connection"]=="connected")
    assert row["channels"]==["weight"] and row["capabilities"]==["polling","read"] and row["stage"]=="equipment"
    assert all(s not in json.dumps(evidence) for s in ["fixture-profile","fixture-session","untrusted", "12.5"])
    assert not any(r["connection"]=="connected" and r["device"] in ("robot", "utm") for r in evidence["devices"])
    session.measurement["received_at"]=101.
    assert route.equipment_for_planning(c,ctx)==evidence
    session.id="new-session"
    assert route.equipment_for_planning(c,ctx)!=evidence
    session.measurement["received_at"]=95.
    assert not any(r["connection"]=="connected" for r in route.equipment_for_planning(c,ctx)["devices"])


@pytest.mark.parametrize("wrong",["revision","injected_transport","invalid_sample","closed"])
def test_wrong_or_synthetic_serial_session_is_never_connected(monkeypatch,serial_owner,wrong):
    owner,s=serial_owner
    if wrong=="revision":
        owner.store.list=lambda:[{**s.profile,"revision":9}]
    elif wrong=="injected_transport":
        owner.transport_factory=bomb
    elif wrong=="invalid_sample":
        s.measurement["valid"]=False
    else:
        s.transport_closed=True
    assert owner.cached_planning_connections()==[]


def test_mqtt_receipt_only(monkeypatch):
    c,ctx=environment("live")
    m=SimpleNamespace(condition=threading.Condition(),closed=False,connected=True,connection_epoch="one",
                      received=19.,MAX_AGE=15.,last_access=8.,read=bomb,_request=bomb)
    monkeypatch.setattr(monitoring,"_mqtt_monitors",{("private-host","private-serial"):m})
    monkeypatch.setattr(monitoring.time,"monotonic",lambda:20.)
    result=route.equipment_for_planning(c,ctx)
    row=next(r for r in result["devices"] if r["connection"]=="connected")
    assert row["channels"]==["print"] and not row["capabilities"] and row["stage"] is None
    assert "private-" not in json.dumps(result) and m.last_access==8.
    m.received=20.
    assert route.equipment_for_planning(c,ctx)==result
    m.received=3.
    assert not any(r["connection"]=="connected" for r in route.equipment_for_planning(c,ctx)["devices"])


def test_recording_cannot_become_live_evidence(monkeypatch):
    c,ctx=environment("test")
    monkeypatch.setattr("agents.core.orchestrator.capabilities.time.time",lambda:20.)
    monkeypatch.setattr(route,"cached_planning_connections",bomb)
    row={"owner":"equipment_agent","capability":"cas.mass","run_id":"run-A", "cycle":3,
         "specimen_id":"S1","mode":"test","source":"recording_only","status":"ready",
         "evidence_refs":["fixture"],"observed_at":10., "expires_at":30., "binding":"fixture"}
    c._state.run_metadata["availability_reports"]={"equipment_agent":{"cas.mass":row}}
    ctx["owner_reports"]={"equipment_agent":{"cas.mass":availability_view(row,20.)}}
    assert any(r["connection"]=="simulated" for r in route.equipment_for_planning(c,ctx)["devices"])
    clock_row = ctx["owner_reports"]["equipment_agent"]["cas.mass"]
    assert clock_row["status"] == "ready"
    row["expires_at"] = 20.
    assert not any(r["connection"] != "unknown" for r in route.equipment_for_planning(c,ctx)["devices"])
    row["expires_at"] = 30.
    row["specimen_id"]="wrong"
    assert not any(r["connection"]!="unknown" for r in route.equipment_for_planning(c,ctx)["devices"])
