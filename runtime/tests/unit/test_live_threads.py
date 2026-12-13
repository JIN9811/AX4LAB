"""Single-operator Chat continuity. All stores are disposable."""
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.live_conversation import register

URL = "/api/planning/chat/threads"
HOST = "http://127.0.0.1:7861"


def test_live_deployment_compares_bytes_links_and_routes(tmp_path):
    from pathlib import Path
    import shutil
    from scripts.check_live_deployment import check, files
    source = Path(__file__).resolve().parents[2]
    for name in files(source):
        dst = tmp_path / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / name, dst)
    assert check(source, tmp_path) == []
    (tmp_path / "web/static/live_threads.js").unlink()
    (tmp_path / "web/static/live_gui_icons/orchestrator.svg").unlink()
    (tmp_path / "app/live_threads.py").write_text('# @router.post("/api/planning/chat/threads")')
    (tmp_path / "web/templates/index.html").write_text('<!-- href="/ide/live-canvas" -->')
    (tmp_path / "web/static/route_review.js").write_text('stale')
    errors = "\n".join(check(source, tmp_path))
    assert "missing: web/static/live_threads.js" in errors
    assert "missing: web/static/live_gui_icons/orchestrator.svg" in errors
    assert "route: /api/planning/chat/threads" in errors
    assert "link: web/templates/index.html" in errors
    assert "digest: web/static/route_review.js" in errors


def browser(root, ip="127.0.0.1", origin=HOST):
    app = FastAPI()
    register(app, lambda: SimpleNamespace(_paths=SimpleNamespace(memory_root=root)))
    return TestClient(app, base_url=HOST, client=(ip, 8765), headers={"Origin": origin})


def test_six_text_alternatives_are_retained_without_authority(tmp_path):
    c = browser(tmp_path)
    plans = [dict(name=str(i), review_digest=str(i)*64, revision=i, stage_path=["analysis"],
                  holds=[], metrics=[], clarifications=0, conditions=["size: 10 mm"]) for i in range(6)]
    body = {"action":"save", "snapshot":{"scope":"ctx","alternatives":plans}}
    result = c.post(URL, json=body).json()
    restored = browser(tmp_path).post(URL, json={"action":"read","id":result["id"]}).json()
    assert [p["name"] for p in restored["snapshot"]["alternatives"]] == list("012345")
    plans[0]["execution_enabled"] = True
    assert c.post(URL, json=body).is_client_error


def test_new_browser_and_restart_restore_but_never_overwrite(tmp_path):
    a, b = browser(tmp_path), browser(tmp_path)
    assert a.post(URL, json={"action":"list"}).json() == {"threads":[]}
    data = {"action":"save", "revision":0, "snapshot":{"draft":"어디까지?", "scope":"ctx"},
            "append":[{"question":"목표?", "answer":"$F$ = 25 N", "scope":"ctx"}]}
    saved = a.post(URL, json=data)
    assert saved.status_code == 200
    first = saved.json()
    assert first["revision"] == 1 and first["id"]
    assert b.post(URL, json={"action":"list"}).json()["threads"][0]["title"] == "목표?"
    key = {"id":first["id"]}
    read = b.post(URL, json={"action":"read", **key})
    assert read.headers["cache-control"] == "no-store"
    assert read.json()["turns"] == data["append"]
    assert read.json()["snapshot"]["draft"] == "어디까지?"
    update = {**data, **key, "revision":1, "append":[], "snapshot":{"scope":"ctx","draft":"new"}}
    assert a.post(URL, json=update).json()["revision"] == 2
    assert b.post(URL, json={**data, **key, "revision":1}).status_code == 409
    assert b.post(URL, json={"action":"delete", **key, "revision":1}).status_code == 409
    assert b.post(URL, json={"action":"read", **key}).json()["turns"] == data["append"]
    assert b.post(URL, json={"action":"delete", **key, "revision":2}).is_success
    assert a.post(URL, json={"action":"read", **key}).status_code == 404
    assert a.post(URL, json=update).status_code == 409


@pytest.mark.parametrize("ip,origin,headers", [
    ("192.0.2.1", HOST, {}), ("127.0.0.1","http://localhost:7861",{}),
    ("127.0.0.1",HOST,{"x-forwarded-for":"127.0.0.1"})])
def test_only_direct_same_origin_workstation(tmp_path, ip, origin, headers):
    assert browser(tmp_path,ip,origin).post(URL, json={"action":"list"}, headers=headers).status_code == 403
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("snapshot", [{"draft":"a"*2001}, {"draft":"password: test-secret"},
    {"approved":True}, {"brief":{"goal":"hello","alternative_to":"old"}}, {"alternatives":[{}]*7}])
def test_reject_secrets_and_executable_fields(tmp_path, snapshot):
    c = browser(tmp_path)
    r = c.post(URL, json={"action":"save","revision":0,"snapshot":{"scope":"ctx",**snapshot}})
    assert r.status_code == 422 and "test-secret" not in r.text
    assert c.post(URL,json={"action":"list"}).json() == {"threads":[]}
