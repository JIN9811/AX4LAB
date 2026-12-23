"""Pending close after a legacy admission failure. No control requests."""
import json
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
import pytest
from app import workcell_release as release, platen_return
from device_bridges.lerobot import saved_runs


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["idle","working","unknown","attachment","other","missing","offline"])
async def test_closed_refusal_needs_the_same_history_and_an_idle_console(tmp_path,monkeypatch,outcome):
    c=NS(_deps=NS(run_root=tmp_path))
    cell=NS(path=tmp_path/'cell')
    owner=json.dumps(["r",0,"a"])
    step=dict(id="remove",operation="remove",status="unknown",session="x",ended="now")
    pair=(object(),dict(task=dict(task_id="pickup"),transfer_id="prior"))
    monkeypatch.setattr(platen_return, "declined_close", lambda *a: None if outcome=="missing" else pair)
    receipt=AsyncMock(return_value="digest")
    if outcome=="other":receipt.side_effect=ValueError("different transfer")
    monkeypatch.setattr(platen_return,"return_receipt",receipt)
    calls=[]
    async def get(method,path,target):
        calls.append((method,path,target))
        return dict(backend=dict(connected=outcome!="offline", mode="planning",environment="physical",
                       busy=outcome=="working",unresolved=outcome=="unknown",attachment=outcome=="attachment"))
    monkeypatch.setattr(saved_runs,"_request",get)
    if outcome=="other":
        with pytest.raises(ValueError):
            await release._unstarted_removal(c,cell,{},owner,step)
        assert not calls
        return
    r=await release._unstarted_removal(c,cell,{},owner,step)
    if outcome=="idle":
        assert r==dict(source="robot",status="REFUSED",not_dispatched=True,receipt="digest",
                       transfer_id="prior",task_id="pickup")
    else:assert r is None
    assert calls==([] if outcome=="missing" else [("GET","/status","physical")])
