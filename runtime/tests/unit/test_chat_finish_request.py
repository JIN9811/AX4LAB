"""Explicit one-run printer settings open a local review, never an execution."""
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import APIRouter, Request, Response

from app import chat_settings, live_conversation as chat

ORIGINAL = "이번 1런에만 왼쪽 425번 프린터의 post_print_action을 lower_bed로 설정해 줘."
REPHRASED = "이번 실험에만 왼쪽 425 프린터의 출력 후 동작 post_print_action을 lower_bed로 변경해 줘."


@pytest.fixture
def conversation(monkeypatch):
    group = NS(key="printer.autoejection", label="Printer finish", scopes=["workspace_default", "next_run"],
               targets=lambda: [{"id": "a", "label": "3DP-20P-425"}, {"id": "b", "label": "3DP-20P-450"}],
               apply=Mock(), preview=Mock())
    registry = NS(describe=lambda topic: [dict(key=group.key, fields=[dict(key="post_print_action", access="review")],
                                               scopes=group.scopes)] if topic == "printer" else [],
                  get=lambda key: group if key == group.key else None)
    complete = AsyncMock(return_value=NS(text='{"answer":"normal chat"}'))
    owner = NS(_settings_registry=registry, _deps=NS(agent_context=NS(complete=complete)),
               _state=NS(run_id="run"), _planning_session_id="session")
    router = APIRouter()
    chat.register(router, lambda: owner)
    endpoint = next(r.endpoint for r in router.routes if r.path == "/api/planning/chat")
    monkeypatch.setattr(chat, "chat_options", lambda _: dict(available=True, local_recall=True, route_revision="rev"))
    monkeypatch.setattr(chat, "public_references", lambda *_: [])

    async def ask(message, client="127.0.0.1"):
        request = Request(dict(type="http", method="POST", scheme="http", path="/api/planning/chat",
                               server=("localhost", 80), client=(client, 1234),
                               headers=[(b"host", b"localhost"), (b"origin", b"http://localhost")]))
        turn = chat.Turn(message=message, mode="chat", session_id="session", run_id="run", route_revision="rev")
        return await endpoint(request, turn, Response())

    return ask, complete, group


@pytest.mark.asyncio
@pytest.mark.parametrize("text", [ORIGINAL, REPHRASED, ORIGINAL.replace("1런에만", "런만").replace("425번", "450번").replace("왼쪽", "오른쪽")])
async def test_literal_finish_opens_only_local_setting_choice(conversation, text):
    ask, complete, group = conversation
    result = await ask(text)
    card = result["settings"]
    assert "handoff" not in result and card["status"] == "select" and card["scope"] == "next_run"
    assert [g["key"] for g in card["groups"]] == [group.key]
    assert card["ticket"] and card["digest"]
    assert [row["id"] for row in card["groups"][0]["targets"]] == ["a", "b"]
    assert chat_settings.literal_finish(text)["patch"] == {"post_print_action": "lower_bed"}
    complete.assert_not_awaited()
    group.preview.assert_not_called()
    group.apply.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("text", [
    f'"{ORIGINAL}"', "코드에서 " + ORIGINAL, ORIGINAL + " 그리고 실행해.",
    ORIGINAL.replace("설정해 줘.", "설정하지 마."), ORIGINAL.replace("1런", "2런"),
    ORIGINAL.replace("425번", "425번과 450번"), ORIGINAL.replace("lower_bed", "custom"),
    ORIGINAL.replace("1런에만", "기본값으로"), "프린터 설정 옵션을 알려줘.",
])
async def test_other_requests_keep_normal_chat_backend(conversation, text):
    ask, complete, _ = conversation
    assert (await ask(text))["answer"] == "normal chat"
    complete.assert_awaited_once()


@pytest.mark.asyncio
async def test_no_local_review_outside_existing_browser_scope(conversation):
    ask, complete, _ = conversation
    assert (await ask(ORIGINAL, client="192.0.2.3"))["answer"] == "normal chat"
    complete.assert_awaited_once()


def test_single_run_alias_does_not_hide_a_conflicting_scope():
    assert chat_settings._scope_evidence(ORIGINAL + " 기본값") == {"workspace_default", "next_run"}
    assert chat_settings._scope_evidence(ORIGINAL.replace("1런", "11런")) == set()
