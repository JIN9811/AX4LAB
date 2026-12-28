"""Archive transport integration without models or equipment."""

from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agents.harness.native_gateway import Inference, gateway, ground_summary
from agents.harness.profiles import PREFIX, ROOT, compile_profiles, project_request
from app import workcell_hud
from app.live_card_registry import PAGES
from app.recorded_review import recorded_review_router
from backends.llm_lease import LLMLeaseCoordinator


@pytest.fixture
def record():
    return {
        "run_id": "run-one",
        "cycle": 1,
        "cycles": [1],
        "specimen_id": "s1",
        "stages": {"manipulation": {"attempts": 4, "status": "completed"}},
        "measurement": {
            "mass_g": 31.32,
            "peak_force_N": 49.03325,
            "full_curve_peak_force_N": 4805.2585,
        },
        "cell": {"side": "left", "printer": {"station": "printer_left", "action": "lower_only"}},
    }


async def test_archive_wire_and_owner_resources(record):
    mcp = pytest.importorskip("mcp")
    from mcp.client.streamable_http import streamable_http_client

    profiles = compile_profiles()
    receipts = {}
    binding = Inference("http://unused.invalid", "unused", LLMLeaseCoordinator())
    async with (
        gateway(record, profiles, binding, receipts) as (base, token),
        httpx.AsyncClient(trust_env=False) as client,
    ):
        assert (await client.post(base + "/mcp")).status_code == 401
        client.headers["Authorization"] = "Bearer " + token
        async with (
            streamable_http_client(base + "/mcp", http_client=client) as (
                read,
                write,
                _,
            ),
            mcp.ClientSession(read, write) as session,
        ):
            await session.initialize()
            tools = (await session.list_tools()).tools
            resources = (await session.list_resources()).resources
            assert {t.name for t in tools} == {p.tool.name for p in profiles.values()}
            assert len(resources) == len(tools)
            for name, profile in profiles.items():
                assert profile.tool.card in {c.id for c in PAGES[name]}
                data = await session.call_tool(profile.tool.name, {})
                assert not data.isError and data.structuredContent["cycle"] == 1
            for resource in resources:
                result = await session.read_resource(resource.uri)
                assert "run-one" in result.contents[0].text
    assert binding.lease.status()["active_count"] == 0
    assert receipts["read_transfer"]["data"]["attempts"] == 4
    messages = [{"role": "system", "content": ROOT}]
    ground_summary(messages, receipts)
    assert all(n in messages[0]["content"] for n in ("31.32", "49.03325", "4805.2585"))


def test_role_filter_and_unknown_cycle(tmp_path):
    profiles = compile_profiles()
    name = PREFIX + "read_measurement"
    tools = [{"function": {"name": t}} for t in ("agent", "run_shell_command", name)]
    _, _, visible = project_request(
        {"messages": [{"content": profiles["analysis"].prompt}], "tools": tools}, profiles
    )
    assert [t["function"]["name"] for t in visible] == [name]

    async def resolve():
        return None

    app = FastAPI()
    app.include_router(recorded_review_router(tmp_path, resolve))
    client = TestClient(app)
    url = "/api/workbench/recorded/missing/turns"
    assert client.post(url, json={"question": "Mass?", "cycle": 1}).status_code == 404
    assert (
        client.post(url, json={"question": "Mass?", "cycle": 1, "run_id": "other"}).status_code
        == 422
    )
    assert not list(tmp_path.iterdir())


def test_hud_never_borrows_another_specimen_or_cycle(monkeypatch, record, tmp_path):
    monkeypatch.setattr(workcell_hud, "cycle_outcome", lambda *args: record.copy())
    monkeypatch.setattr(
        workcell_hud,
        "trace",
        lambda *args: {
            "cycles": [
                {"loop": 0, "side": "right", "specimen_id": "other"},
                {"loop": 1, "side": "right", "specimen_id": "s1", "preview": True},
            ]
        },
    )
    state = SimpleNamespace(stage="vision", loop_count=0, run_id="unrelated", is_paused=False)
    hud = workcell_hud.project(tmp_path, "run-one", 1, state)
    assert hud["scope"] == "recorded" and hud["agents"]["manipulation"]["side"] is None
    assert hud["agents"]["analysis"]["mass_g"] == 31.32
    assert hud["agents"]["vision"]["stage_status"] == "missing"
    assert set(hud["agents"]) == set(PAGES)


def test_active_hud_uses_same_cycle_transfer_before_utm(tmp_path, monkeypatch):
    def absent(*args):
        raise FileNotFoundError

    monkeypatch.setattr(workcell_hud, "cycle_outcome", absent)
    monkeypatch.setattr(
        workcell_hud,
        "trace",
        lambda *args: {
            "cycles": [
                {"loop": 0, "side": "right", "mass_g": 82},
                {
                    "loop": 1,
                    "side": "left",
                    "mass_g": 31.32,
                    "events": [
                        {"operation": "transfer", "stage": "manipulation", "status": "running"},
                        {"operation": "transfer", "stage": "manipulation", "status": "completed"},
                    ],
                },
            ]
        },
    )
    state = SimpleNamespace(stage="equipment", loop_count=1, run_id="active", is_paused=False)
    hud = workcell_hud.project(tmp_path, "active", None, state)
    assert hud["cycle"] == 2 and hud["scope"] == "live"
    assert hud["agents"]["analysis"]["mass_g"] == 31.32
    assert hud["agents"]["manipulation"]["side"] == "left"
    assert hud["agents"]["manipulation"]["stage_status"] == "completed"
    assert hud["agents"]["equipment"]["stage_status"] == "running"


def test_catalog_keeps_role_names_distinct_and_never_dispatches(tmp_path):
    from mcp_tools.catalog import operations
    from mcp_tools.tool_registry import ToolRegistry

    registry = ToolRegistry()
    registry.register("shared.read", lambda payload: pytest.fail("unexpected execution"))
    for owner in ("specimen", "vision"):
        directory = tmp_path / owner
        directory.mkdir()
        (directory / "module.yaml").write_text(
            f"module:\n  id: {owner}\n  tools: [shared.read]\n  harness:\n    allowed_tools: [accept]\n"
        )
    view = operations(registry, tmp_path)
    assert [row["id"] for row in view["actions"]] == ["specimen.accept", "vision.accept"]
    assert view["operations"][0]["declared_by"] == ["specimen", "vision"]


def test_service_can_find_default_node_install_and_respects_override(tmp_path, monkeypatch):
    from agents.harness.native_session import executable

    monkeypatch.setenv("PATH", "")
    monkeypatch.delenv("AX4LAB_AGENT_CLI", raising=False)
    monkeypatch.setenv("NVM_DIR", str(tmp_path))
    (tmp_path / "alias").mkdir()
    (tmp_path / "alias/default").write_text("v22\n")
    for version in ("22.9.1", "22.10.1", "23.2.0"):
        folder = tmp_path / "versions/node" / ("v" + version) / "bin"
        folder.mkdir(parents=True)
        for name in ("node", "qwen"):
            path = folder / name
            path.touch(mode=0o755)
    assert executable() == str(tmp_path / "versions/node/v22.10.1/bin/qwen")
    monkeypatch.setenv("AX4LAB_AGENT_CLI", "explicit-but-missing")
    assert executable() is None


def test_station_summary_tracks_refills_without_leaking_a_previous_print():
    from types import SimpleNamespace

    stations = ["printer_left", "printer_right"]
    items = [
        dict(ordinal=1, station=stations[0], status="testing"),
        dict(ordinal=2, station=stations[1], status="printing", print_job_id="job-2"),
        dict(ordinal=3, station=stations[0], status="printing", print_job_id="job-3"),
    ]
    schedule = dict(
        run_id="r", equipment={"released": 1},
        station_progress={
            stations[0]: dict(ordinal=1, id="job-1", percent=100),
            stations[1]: dict(ordinal=2, id="job-2", percent=47),
        },
        forecast={"events": [
            dict(n=2, station=stations[1], stage="print", end_s=110),
            dict(n=3, station=stations[0], stage="print", end_s=140),
        ]},
    )
    state = SimpleNamespace(run_id="r", run_metadata={
        "specimen_pipeline": {"limit": 10, "completed": 0, "items": items},
        "workcell_schedule": schedule,
    })
    result = workcell_hud.station_summary(state)
    assert result["testing"]["ordinal"] == 1
    left, right = (result["printers"][station] for station in stations)
    assert left["ordinal"] == 3 and "percent" not in left and left["finish_s"] == 140
    assert right["percent"] == 47 and right["finish_s"] == 110
    schedule["run_id"] = "other"
    assert "percent" not in workcell_hud.station_summary(state)["printers"][stations[1]]


def test_monitor_uses_only_the_current_owner_and_can_stand_by(tmp_path, monkeypatch):
    from app import recorded_review

    owner = SimpleNamespace(stage="idle", run_id="empty", mode="test")
    application = FastAPI()
    application.include_router(recorded_review_router(tmp_path, None, state=lambda: owner))
    client = TestClient(application)
    path = "/api/virtual-lab/monitor"
    assert client.get(path).json() == {"scope": "idle"}
    owner.stage, owner.run_id = "equipment", "active"

    def project(root, run_id, cycle, state):
        assert root == tmp_path and state is owner and cycle is None
        return {"scope": "live", "run_id": run_id}

    monkeypatch.setattr(recorded_review, "project", project)
    response = client.get(path)
    assert response.json() == {"scope": "live", "run_id": "active", "mode": "test"}
    assert "no-store" in response.headers["cache-control"]


def test_hud_projects_only_current_orchestrator_successor():
    state = SimpleNamespace(run_id="r", experiment_id="e", loop_count=8, run_metadata={})
    control = state.run_metadata["latest_orchestrator_control_plane"] = {
        "run_id": "r", "experiment_id": "e", "loop_id": 8, "stage": "equipment",
        "next_action": {"next_stage": "equipment"},
        "route_state": {"route": [{"stage": "equipment", "purpose": "Compression test"},
                                  {"stage": "analysis", "purpose": "Compute metrics"}]},
    }
    assert workcell_hud._route(state, "equipment") == {
        "task": "Compression test", "next_stage": "analysis", "next_task": "Compute metrics"}
    assert workcell_hud._route(state, "complete") == {}
    control["loop_id"] = 7
    assert workcell_hud._route(state, "equipment") == {}
