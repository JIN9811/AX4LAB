"""Check local owner responses across observer expiry. No actual HTTP, devices or model calls."""
from copy import deepcopy
from unittest.mock import AsyncMock
import json

import httpx
import pytest

from backends import vllm_client
from backends.openai_client import OpenAIBackend
from test_orchestrator_decision import context, decision, state
from test_owner_native_decisions import route



def fixture(tmp_path, monkeypatch, *, expire="age", on_check="success"):
    now, gets = [50.], []
    def change(_message):
        if expire=="age":
            now[0] += 13
        elif expire=="cleared":
            local._serving.clear()
        elif expire=="token":
            now[0] += 13
            row["access_token"]="changed-private-key"
        elif expire=="base":
            now[0] += 13
            row["base_url"]="https://other-private.invalid"
        elif expire=="model":
            now[0] += 13
            row["model"]="other-private-model"
        elif expire=="registration":
            local._endpoint_routes.clear()
        elif expire=="active":
            now[0] += 13
            ctx.active_backend="openai"
            base.primary_backends["openai"]=api
        elif expire=="client":
            replacement = vllm_client.VLLMBackend()
            replacement._endpoint_routes=deepcopy(local._endpoint_routes)
            base.primary_backends["vllm"]=replacement
            now[0] += 13

    def choose(*_):
        return "prepare_handoff", {"candidate":"design","reason":"selected","evidence_refs":["context:a"]}

    ctx, posts = route("orchestrator",tmp_path,monkeypatch,choose,edit=lambda config:config.pop("llm"),mutate=change)
    base = ctx._base
    local = base.primary_backend
    row=local._endpoint_routes["alpha"]
    row["id"]="alpha"
    local._serving["alpha"]=(deepcopy(row),now[0]+12)
    local._serving["worker"]=(dict(id="worker"),now[0]+999)
    api=OpenAIBackend(api_key="private-api-key")
    api._endpoint_routes={"alpha":dict(provider="openai",model="remote-private",base_url="https://private.invalid",
                                        access_token="private-api-key")}
    base.backend_fallbacks["vllm"]="openai"
    base.fallback_backends["vllm"]=api
    monkeypatch.setattr(vllm_client,"monotonic",lambda:now[0])
    async def get(self,url,**kw):
        assert url==row["base_url"].rstrip("/")+"/models"
        gets.append(url)
        req=httpx.Request("GET",url)
        if expire=="timeout" and len(gets)==1:
            raise httpx.ReadTimeout("private-timeout")
        if expire=="negative" and len(gets)==1:
            return httpx.Response(200,request=req,json={"data":[]})
        if on_check=="timeout":
            raise httpx.ReadTimeout("failed-private")
        if on_check=="disabled":
            local._probe_epoch+=1
            local._serving.pop("alpha",None)
        if on_check=="mutated":
            row["access_token"]="changed-private-key"
        if on_check=="client":
            base.primary_backends["vllm"]=api
        return httpx.Response(200,request=req,json={"data":[dict(id=row["model"],ready=on_check!="negative")]})
    monkeypatch.setattr(httpx.AsyncClient,"get",get)
    hook=httpx.AsyncClient.post
    async def post(self,url,**kw):
        if expire in ("timeout","negative"):
            await local.refresh_serving(["endpoint:alpha"])
            assert local.is_serving("endpoint:alpha") is False
        return await hook(self,url,**kw)
    monkeypatch.setattr(httpx.AsyncClient,"post",post)
    return ctx, posts, gets, local


@pytest.mark.parametrize("case,check,probes", [("steady","success",0), ("age","success",1), ("timeout","success",2)])
async def test_same_endpoint_once_after_local_probe_gap(tmp_path,monkeypatch,case,check,probes):
    ctx,posts,gets,local=fixture(tmp_path,monkeypatch,expire=case,on_check=check)
    handoff=AsyncMock(return_value={"ok":True})
    result=await decision.decide_orchestration(state(),ctx,context=context(),handlers={"prepare_handoff":handoff})
    assert result["status"]=="prepared",result.get("reason")
    assert len(posts)==1 and len(gets)==probes and local.is_serving("endpoint:alpha")
    assert posts[0]["model"]==local._endpoint_routes["alpha"]["model"]
    handoff.assert_awaited_once_with({"candidate":"design"})


@pytest.mark.parametrize("case,check,probes", [
    ("cleared","success",0),("active","success",0),("negative","success",1),("client","success",0),
    ("token","success",0),("base","success",0),("model","success",0),("registration","success",0),
    ("age","mutated",1), ("age","client",1), ("age","disabled",1),("age","timeout",1),("age","negative",1),
])
async def test_changed_ownership_or_unconfirmed_model_discards_reply(tmp_path,monkeypatch,case,check,probes):
    ctx,posts,gets,local=fixture(tmp_path,monkeypatch,expire=case,on_check=check)
    handoff=AsyncMock(return_value={"ok":True})
    result=await decision.decide_orchestration(state(),ctx,context=context(),handlers={"prepare_handoff":handoff})
    assert result["status"]=="failed" and not result.get("trace"),result.get("reason")
    assert "EndpointBindingChanged" in result["reason"] and "phase=after_inference" in result["reason"]
    assert not any(secret in json.dumps(result) for secret in ("private-", "-private", "private.invalid"))
    assert len(posts)==1 and len(gets)==probes
    handoff.assert_not_awaited()
