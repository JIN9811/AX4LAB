"""Physical console recovery and the workcell reservation. No ROS or motor I/O."""
import asyncio
import json

from fastapi import HTTPException
import pytest

from device_bridges.lerobot import task_console
from device_bridges.lerobot.console_transport import ConsoleResponse
from experiments.workcell import Workcell, Busy


class Console:
    def __init__(self):
        self.run = dict(id="manual-1", execution_target="physical", status="FAILED", error="transport lost")
        self.calls = []
        self.status = 200

    async def request(self, method, path, **kwargs):
        self.calls.append((method, path, kwargs.get("target")))
        if method == "GET":
            assert path == "/runs/manual-1"
            return response(200, self.run)
        assert path == "/mtc/recover"
        if self.status == 504:
            raise HTTPException(504, "Reply lost")
        return response(self.status, {"recovery": {"motion_executed": False}, "active_run": None})


def response(status, obj):
    return ConsoleResponse(status, "application/json", json.dumps(obj).encode())


@pytest.fixture
def cell(tmp_path, monkeypatch):
    cell = Workcell(tmp_path)
    monkeypatch.setattr(task_console, "_workcell", lambda: cell)
    return cell


def reserve(cell):
    ticket = cell.begin_manual("rs.run.start")
    cell.record_manual(ticket, {"id":"manual-1", "status":"STARTING"})
    assert cell.occupied() == ["utm_platen"]


def recover(console, target="physical"):
    return asyncio.run(task_console.manual_request(console, "POST", "/mtc/recover", target=target))


@pytest.mark.parametrize("reserved", [True, False])
@pytest.mark.parametrize("failure", [409, 503, 504])
def test_retry_after_rejected_or_lost_recovery(cell, reserved, failure):
    if reserved:
        reserve(cell)
    console = Console()
    console.status = failure
    if failure == 504:
        with pytest.raises(HTTPException):
            recover(console)
    else:
        assert recover(console).status_code == failure
    assert cell.occupied() == (["utm_platen"] if reserved else [])
    console.status = 200
    assert recover(console).status_code == 200
    assert cell.occupied() == []
    assert console.run["status"] == "FAILED"
    if reserved:
        assert console.calls == [("GET", "/runs/manual-1", "physical"),
                                 ("POST", "/mtc/recover", "physical")] * 2


@pytest.mark.parametrize("change", [dict(status="RUNNING"), dict(status="UNKNOWN"),
                                    dict(id="manual-2"), dict(execution_target="isaac")])
def test_no_recovery_for_wrong_or_outstanding_run(cell, change):
    reserve(cell)
    console = Console()
    console.run.update(change)
    with pytest.raises(HTTPException) as exc:
        recover(console)
    assert exc.value.status_code == 409
    assert cell.occupied() == ["utm_platen"]
    assert console.calls == [("GET", "/runs/manual-1", "physical")]


def test_independent_target_and_other_motor_recovery_are_not_released(cell):
    cell.begin_manual("rs.recovery.start")
    console = Console()
    assert recover(console, "isaac").status_code == 200
    with pytest.raises(HTTPException):
        recover(console)
    assert console.calls == [("POST", "/mtc/recover", "isaac")]
    assert cell.occupied() == ["utm_platen"]


def test_recovery_is_serialized(cell):
    reserve(cell)
    owner, session = cell.begin_mtc_recovery()
    with pytest.raises(Busy):
        cell.begin_mtc_recovery()
    assert not cell.finish_mtc_recovery(owner, session, reconciled=False)
    assert recover(Console()).status_code == 200


@pytest.mark.parametrize("target", ["physical","isaac"])
def test_bridge_recovery_advertises_its_own_route_and_same_target(monkeypatch,cell,target):
    from fastapi import FastAPI
    import httpx
    from device_bridges.lerobot import manipulation_api

    app = FastAPI()
    app.include_router(manipulation_api.router)
    calls = []

    def handle(req):
        calls.append((req.method,req.url.path,req.headers.get("X-AX4LAB-Target")))
        if req.url.path == "/api/mtc/recovery":
            return httpx.Response(200,json={"recovery_api":dict(method="POST",path="/api/mtc/recover",body={})})
        if req.url.path == "/api/session":
            return httpx.Response(200,json={"token":"test"})
        assert req.url.path == "/api/mtc/recover"
        return httpx.Response(200,json=dict(recovery=dict(motion_executed=False),active_run=None))

    monkeypatch.setattr(manipulation_api,'_client',lambda: httpx.AsyncClient(
        transport=httpx.MockTransport(handle),base_url="http://127.0.0.1"))
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://127.0.0.1") as client:
            info=await client.get("/api/manipulation/mtc/recovery", headers={"X-AX4LAB-Target":target})
            action=info.json()["recovery_api"]
            assert action["path"]=="/api/manipulation/mtc/recover"
            result=await client.request(action["method"],action["path"],headers=action["headers"],json=action["body"])
            assert result.status_code==200
    asyncio.run(run())
    assert calls[-1]==("POST","/api/mtc/recover",target)
    assert not cell.occupied()
