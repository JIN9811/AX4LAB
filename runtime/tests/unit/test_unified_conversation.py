"""One browser thread over real Chat, System, planning and review handlers."""

import asyncio
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import APIRouter, FastAPI

from app import chat_attachment_routes, chat_settings, live_conversation, recorded_review
from app.routes.live_planning import install_live_planning
from app.unified_conversation import BASE

SCOPE = {"session_id": "session", "run_id": "live-run", "route_revision": "revision"}
URL = "http://127.0.0.1:8021"


def build(owner):
    app = FastAPI()
    app.state.experiment_devices = NS(busy=lambda: False)
    router = APIRouter(route_class=chat_attachment_routes.LiveMessageRoute)
    _, planning = install_live_planning(app, NS(live_messages=router, controller=owner))
    live_conversation.register(router, lambda: owner, planning=planning)
    app.include_router(router)
    return app


@pytest.fixture
def owner(monkeypatch, tmp_path):
    def options(_):
        return {"available": True, "local_recall": True, "route_revision": "revision"}

    monkeypatch.setattr(live_conversation, "chat_options", options)
    monkeypatch.setattr(chat_attachment_routes, "chat_options", options)
    monkeypatch.setattr(live_conversation, "public_references", lambda *_: [])
    context = NS(complete=AsyncMock(return_value=NS(text='{"answer":"Private browser answer."}')))
    return NS(
        _paths=NS(memory_root=tmp_path),
        _deps=NS(agent_context=context, run_root=tmp_path),
        _planning_session_id="session",
        _state=NS(run_id="live-run", run_metadata={}, is_paused=False),
        _broadcast_event=AsyncMock(),
        _planning_request_lock=asyncio.Lock(),
        _planning_handoff_active=lambda: False,
        _run_task=None,
        _run_starting=False,
        _admitting_execution=False,
        snapshot=dict,
        planning_message=AsyncMock(
            return_value={
                "ok": True,
                "message": "OK",
                "session": {
                    "messages": [
                        {"role": "operator", "content": "Prepare", "transcript_index": 7},
                        {"role": "orchestrator", "content": "Reviewed plan", "transcript_index": 8},
                    ]
                },
            }
        ),
        planning_setup_action=AsyncMock(return_value={"ok": True, "status": "confirmed"}),
    )


def client(owner, cookies=None):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=build(owner)),
        base_url=URL,
        headers={"Origin": URL},
        cookies=cookies,
    )


def submission(key, lane="auto", **payload):
    return dict(**SCOPE, thread_id="one", client_turn_id=key, target=lane, payload=payload)


async def finish(browser, response):
    assert response.status_code == 202, response.text
    turn_id = response.json()["turn_id"]
    async with asyncio.timeout(5):
        while True:
            step = await browser.get(BASE + "/turns/" + turn_id)
            assert step.status_code == 200, step.text
            state = step.json()
            if state["status"] not in ("queued", "running"):
                return state
            await asyncio.sleep(0.01)


@pytest.mark.asyncio
async def test_reconnect_mixed_owners_and_legacy_routes(owner, tmp_path):
    async with client(owner) as tab:
        initial = await tab.get(BASE + "/threads/one/events")
        assert initial.json() == {"events": [], "next_cursor": 0, "has_more": False}
        q = submission("c", message="private question")
        first = await finish(tab, await tab.post(BASE + "/turns", json=q))
        assert first["answer"] == "Private browser answer."
        prior = (await tab.get(BASE + "/threads/one/events")).json()
        assert [e["kind"] for e in prior["events"]] == [
            "turn.opened",
            "turn.running",
            "turn.answered",
        ]
        async with httpx.AsyncClient(
            transport=tab._transport, base_url=URL, headers={"Origin": URL}, cookies=tab.cookies
        ) as refresh:
            restored = (await refresh.get(BASE + "/turns/" + first["turn_id"])).json()
            assert restored["answer"] == first["answer"]
            for key, payload in (
                ("orca", {"message": "@orc Prepare"}),
                ("sy", {"message": "System?", "mode": "system", "public_question": True}),
            ):
                done = await finish(
                    refresh, await refresh.post(BASE + "/turns", json=submission(key, **payload))
                )
                if key == "orca":
                    assert (done["transcript_index"], done["answer"]) == (8, "Reviewed plan")
                else:
                    assert done["answer"] == first["answer"]
            next_page = await refresh.get(
                BASE + "/threads/one/events", params={"after": prior["next_cursor"]}
            )
            rows = next_page.json()["events"]
            assert [row["target"] for row in rows if row["kind"] == "turn.opened"] == [
                "orc",
                "system",
            ]
            assert len({e["event_id"] for e in rows}) == 6
            assert rows[0]["seq"] > prior["next_cursor"]
            assert "private" not in next_page.text
        assert (await tab.post(BASE, json={**SCOPE, "mode": "chat", "message": "Hello"})).json()[
            "answer"
        ] == first["answer"]
        assert (
            await tab.post(
                "/api/planning/message", json={"message": "Prepare", "session_id": "session"}
            )
        ).json()["ok"]
        assert all("private" not in str(c).lower() for c in owner._broadcast_event.call_args_list)
        async with client(owner) as other:
            assert (await other.get(BASE + "/threads/one/events")).json()["events"] == []
            assert (await other.get(BASE + "/turns/" + first["turn_id"])).status_code == 404
        async with client(owner, tab.cookies) as restart:
            assert (await restart.get(BASE + "/threads/one/events")).json()["next_cursor"] == rows[
                -1
            ]["seq"]
    contents = (tmp_path / "private_live_chat/events.sqlite3").read_bytes()
    assert b"private question" not in contents and b"Private browser answer" not in contents


@pytest.mark.asyncio
async def test_setup_action_retry_after_restart(owner):
    payload = submission(
        "effect",
        "setup_action",
        action="confirm",
        proposal_id="candidate",
        expected_revision=2,
        request_id="setup-01",
        session_id="session",
        target="next_run",
    )
    async with client(owner) as tab:
        await tab.get(BASE + "/threads/one/events")
        a, b = await asyncio.gather(*(tab.post(BASE + "/turns", json=payload) for _ in range(2)))
        assert a.json()["turn_id"] == b.json()["turn_id"]
        done = await finish(tab, a)
        assert done["result"]["ok"] is True and done["receipt"]["status"] == "confirmed"
        async with client(owner, tab.cookies) as restart:
            retry = await finish(restart, await restart.post(BASE + "/turns", json=payload))
            assert retry["receipt"] == done["receipt"]
            payload["payload"]["action"] = "discard"
            assert (await restart.post(BASE + "/turns", json=payload)).status_code == 409
    owner.planning_setup_action.assert_awaited_once()


@pytest.mark.asyncio
async def test_settings_ticket_stays_in_owner_cookie_and_applies_once(owner, monkeypatch):
    group = NS(
        key="printer.autoejection",
        label="Printer finish",
        scopes=["workspace_default"],
        targets=lambda: [{"id": "unit", "label": "station"}],
        apply=Mock(return_value=NS(revision=2)),
        project=lambda values: values,
        fields_for=lambda _: [],
    )
    before = NS(values={"post_print_action": "original"}, revision=1, target="unit")
    group.preview = lambda _, patch, scope: NS(
        before=before, changes=patch, warnings=[], scope=scope, group=group.key
    )
    owner._settings_registry = NS(
        get=lambda _: group,
        describe=lambda _: [
            {
                "key": group.key,
                "fields": [{"key": "post_print_action", "access": "review"}],
                "scopes": group.scopes,
            }
        ],
    )
    monkeypatch.setattr(
        chat_settings,
        "literal_finish",
        lambda _: {
            "operation": "propose_settings",
            "group": group.key,
            "scope": "workspace_default",
            "patch": {"post_print_action": "lower_bed"},
        },
    )
    async with client(owner) as tab:
        turn = submission(
            "review", message="Set post_print_action to lower_bed as workspace default"
        )
        answer = await finish(tab, await tab.post(BASE + "/turns", json=turn))
        assert answer["status"] == "answered", answer
        card = answer["result"]["settings"]
        assert card["status"] == "review" and tab.cookies.get("ax4lab_settings_operator")
        request = submission(
            "apply", "settings_apply", ticket=card["ticket"], digest=card["digest"], confirmed=True
        )
        for _ in range(2):
            applied = await finish(tab, await tab.post(BASE + "/turns", json=request))
            assert applied["result"] == {"status": "saved"}, applied
        group.apply.assert_called_once()
        assert card["ticket"] not in (await tab.get(BASE + "/threads/one/events")).text


@pytest.mark.asyncio
async def test_cancel_and_recorded_receipts(owner, monkeypatch):
    started = asyncio.Event()

    async def wait(*args, **kwargs):
        started.set()
        await asyncio.Future()

    owner._deps.agent_context.complete.side_effect = wait
    async with client(owner) as tab:
        turn = (await tab.post(BASE + "/turns", json=submission("slow", message="Explain"))).json()
        await asyncio.wait_for(started.wait(), timeout=3)
        stop = await tab.post(BASE + "/turns/" + turn["turn_id"] + "/cancel")
        assert stop.json()["status"] == "cancelled"
        owner.planning_message.assert_not_awaited()
        review = AsyncMock(
            return_value={
                "answer": "Done",
                "run_id": "arch",
                "cycle": 3,
                "tasks": [{"task_id": "task", "parent_task_id": "root", "owner": "analysis"}],
                "calls": [
                    {
                        "task_id": "task",
                        "call_id": "call",
                        "owner": "analysis",
                        "tool": "read_measurement",
                        "status": "completed",
                    }
                ],
                "evidence": [
                    {
                        "call_id": "call",
                        "owner": "analysis",
                        "card": "analysis.measured_response",
                        "data": {"raw": "private"},
                        "url": "/api/review/arch/outcomes?cycle=3",
                    }
                ],
            }
        )
        monkeypatch.setattr(recorded_review, "answer_recorded", review)
        answer = await finish(
            tab,
            await tab.post(
                BASE + "/turns",
                json=submission("r", "recorded", run_id="arch", cycle=3, question="Peak?"),
            ),
        )
        assert answer["evidence_refs"][0]["url"].endswith("cycle=3")
        events = (await tab.get(BASE + "/threads/one/events")).json()["events"]
        assert [e["kind"] for e in events[-3:]] == [
            "task.assigned",
            "tool.completed",
            "turn.answered",
        ]
        assert "private" not in str(events)


@pytest.mark.asyncio
async def test_deliberate_operation_mcp_call_once_and_intent_routes(owner, tmp_path):
    from mcp_tools.operation_server import OperatorEndpoint
    from mcp_tools.tool_registry import ToolRegistry

    registry = owner._deps.agent_context.tools = ToolRegistry()
    observe = Mock(return_value={"ok": True, "message": "private owner reply"})
    registry.register("sample.observe", observe)
    app = build(owner)
    app.state.operation_endpoint = OperatorEndpoint(lambda: owner, tmp_path)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url=URL, headers={"Origin": URL}
    ) as browser:
        for message, expected in (
            ("What is the current run status?", "orc"),
            ("Check planning.js", "system"),
            ("sample.observe", "chat"),
        ):
            response = await browser.post(BASE + "/route", json={"message": message})
            assert response.json() == {"target": expected}
        observe.assert_not_called()
        selection = submission(
            "pick", "operation", name="sample.observe", arguments={"query": "private argument"}
        )
        for _ in range(2):
            turn = await finish(browser, await browser.post(BASE + "/turns", json=selection))
            assert turn["result"]["ok"], turn
            assert turn["receipt_id"] and turn["operation"] == "sample.observe"
        observe.assert_called_once()
        events = await browser.get(BASE + "/threads/one/events")
        assert turn["receipt_id"] in events.text and "private" not in events.text
        blocked = await browser.post(
            BASE + "/turns", json=selection, headers={"X-Forwarded-For": "192.0.2.1"}
        )
        assert blocked.status_code == 403


@pytest.mark.parametrize(
    ("outcome", "status"), [("completed", "answered"), ("started", "failed"), (None, "failed")]
)
def test_worker_interruption_reconciles_receipt_without_dispatch(
    tmp_path, monkeypatch, outcome, status
):
    from app import conversation_journal
    from mcp_tools.operation_receipts import Receipts

    receipts = Receipts(tmp_path)
    journal = conversation_journal.Journal(tmp_path, receipts)
    fields = {**SCOPE, "thread_id": "thread", "client_turn_id": "client", "target": "operation"}
    turn, _ = journal.reserve("browser", fields, "digest")
    uid = turn["turn_id"]
    if outcome:
        receipt, _ = receipts.start("sensor.read", {}, "turn:" + uid)
        if outcome == "completed":
            receipts.finish(receipt, "completed", {"message": "private"})
    with journal.connect(write=True) as db:
        db.execute("UPDATE active SET worker_pid=0")
    monkeypatch.setattr(conversation_journal, "worker_gone", lambda pid: pid == 0)
    terminal = journal.get("browser", uid)
    assert terminal["status"] == status and terminal["interrupted"]
    if outcome:
        assert terminal["receipt_id"] == receipt and "private" not in str(terminal)
    assert not journal.reserve("browser", fields, "digest")[1]
    assert len(journal.events("browser", "thread", 0)["events"]) == 2


@pytest.mark.asyncio
async def test_trace_is_scoped_and_reconnect_does_not_repeat_dispatch(owner, monkeypatch):
    from agents.harness.native_session import observe
    from agents.harness.profiles import PREFIX
    from agents.harness.turn_trace import observe_step

    started, resume = asyncio.Event(), asyncio.Event()

    async def review(*_):
        profiles = {"analysis": NS(tool=NS(name="read_measurement"), version="1.0")}
        tasks, calls = {}, {}

        def emit(part, parent=None):
            event = {"parent_tool_use_id": parent, "message": {"content": [part]}}
            observe(event, profiles, tasks, calls)

        emit({
            "type": "tool_use", "id": "a1", "name": "agent",
            "input": {"subagent_type": "analysis", "prompt": "sensitive prompt"},
        })
        with observe_step("model", "cycle_review", owner="analysis"):
            started.set()
            await resume.wait()
        emit({
            "type": "tool_use", "id": "c1", "name": PREFIX + "read_measurement",
            "input": {"query": "sensitive inputs"},
        }, "a1")
        emit({"type": "tool_result", "tool_use_id": "c1", "content": "sensitive output"}, "a1")
        emit({"type": "tool_result", "tool_use_id": "a1"})
        return {
            "run_id": "arch", "cycle": 3, "answer": "Complete",
            "tasks": list(tasks.values()), "calls": list(calls.values()), "evidence": [],
        }

    handler = AsyncMock(side_effect=review)
    monkeypatch.setattr(recorded_review, "answer_recorded", handler)
    stream = BASE + "/threads/one/events"
    async with client(owner) as tab:
        await tab.get(stream)
        question = submission("trace", "recorded", run_id="arch", cycle=3, question="sensitive question")
        pending = await tab.post(BASE + "/turns", json=question)
        try:
            await asyncio.wait_for(started.wait(), timeout=3)
            page = (await tab.get(stream)).json()
            active = page["active"][0]
            assert active["turn_id"] == pending.json()["turn_id"]
            assert [s["kind"] for s in active["trace"]["steps"]] == ["delegation", "model"]
            assert "sensitive" not in str(page)
            after = {"after": page["next_cursor"]}
            same = (await tab.get(stream, params=after)).json()
            assert not same["events"] and same["next_cursor"] == page["next_cursor"]
            assert "active" not in (await tab.get(BASE + "/threads/other/events")).json()
            async with httpx.AsyncClient(transport=tab._transport, base_url=URL) as other:
                assert "active" not in (await other.get(stream)).json()
        finally:
            resume.set()
        done = await finish(tab, pending)
        final = (await tab.get(stream)).json()
        assert "active" not in final and "sensitive" not in str(final)
        steps = done["trace"]["steps"]
        assert [s["kind"] for s in steps] == ["delegation", "model", "tool"]
        assert all(s["status"] == "completed" and s["elapsed_ms"] >= 0 for s in steps)
        assert steps[2]["parent"] == steps[0]["id"] and steps[2]["id"] == "c1"
        async with client(owner, tab.cookies) as restart:
            restored = (await restart.get(BASE + "/turns/" + done["turn_id"])).json()
            assert restored["trace"] == done["trace"]
        handler.assert_awaited_once()
