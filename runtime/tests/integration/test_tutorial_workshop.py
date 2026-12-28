"""Exercise the checkout's launcher without starting a Live experiment."""
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
from fastapi import FastAPI
from fastapi.templating import Jinja2Templates

from app.routes.tutorials import install_tutorials

ROOT = Path(__file__).resolve().parents[2]


async def test_workshop_lifetime(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    app = FastAPI()
    services = SimpleNamespace(
        RUNTIME_PATHS=SimpleNamespace(runtime_root=ROOT),
        templates=Jinja2Templates(directory=ROOT / "web/templates"),
    )
    install_tutorials(app, services)
    base = "http://127.0.0.1:7861"
    api = "/api/tutorials/workshop"
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=base, timeout=50
        ) as client:
            catalog = (await client.get("/tutorials")).text
            assert all(f"/tutorials/workshop#{i}" in catalog for i in range(1, 13))
            assert (await client.get("/tutorials/workshop")).is_success
            assert (await client.post(api + "/open", headers={"Origin": "https://example.org"})).status_code == 403
            assert (await client.get(api)).json() == {"running": False}
            first = await client.post(api + "/open", headers={"Origin": base})
            url = first.json()["url"]
            assert "token" not in url and first.headers["cache-control"] == "no-store"
            assert (await client.post(api + "/open", headers={"Origin": base})).json()["url"] == url
            async with httpx.AsyncClient(cookies=client.cookies, trust_env=False) as jupyter:
                assert (await jupyter.get(url)).is_success
                for name in ("requested", "run_study", "read_study"):
                    data = (await jupyter.get(url + "/source?name=" + name)).json()
                    assert data["code"] in (ROOT / data["file"]).read_text()
    # The server shutdown releases the child and its port.
    async with httpx.AsyncClient(trust_env=False) as http:
        try:
            await http.get(url)
        except httpx.ConnectError:
            return
        raise AssertionError("Jupyter outlived its parent")


def test_workshop_distribution():
    manifest = json.loads((ROOT / "distribution-files.json").read_text())
    folder = ROOT / "workshops/harness"
    lessons = sorted(folder.glob("[0-9][0-9]_*.ipynb"))
    assert [p.name[:2] for p in lessons] == [f"{n:02d}" for n in range(1, 13)]
    lesson_paths = {p.relative_to(ROOT).as_posix() for p in lessons}
    for resource in ("requirements.lock", "data/examples/reproduction.zip"):
        lesson_paths.add(f"workshops/harness/{resource}")
    assert lesson_paths <= set(manifest["bound_resources"]) & set(manifest["sdist"])
    for source in (ROOT / "workshops/harness/sources.txt").read_text().splitlines():
        assert source in manifest["sdist"]


def test_classroom_replay_preserves_the_original(monkeypatch):
    folder = ROOT / "workshops/harness"
    monkeypatch.syspath_prepend(str(folder))
    from compare import mass_sensitivity, read_study

    report, matches = read_study(folder / "data/examples/reproduction.zip")
    assert report["included"] == 10 and len(matches) == 5 and all(matches.values())
    original = json.dumps(report)
    rows = mass_sensitivity(report, 2)
    assert len(rows) == 10
    assert all(r["scenario_j_per_g"] == r["original_j_per_g"] / 2 for r in rows)
    assert json.dumps(report) == original


def test_private_classrooms(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "workshops/harness"))
    from lab_profile import Profile, initialize, read_profile

    first, second = tmp_path / "first", tmp_path / "second"
    initialize(first, Profile(domain="airless_straight", seed=5))
    initialize(second, Profile())
    initialize(first, Profile())
    assert read_profile(first).seed == 5
    assert read_profile(first).domain == "airless_straight"
    assert read_profile(second).domain == "gyroid"
    assert not list(tmp_path.glob("**/results"))
