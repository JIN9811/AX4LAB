"""Exercise the installed ORC decision binding without a workcell or model."""
import json
from types import SimpleNamespace as NS

import pytest

from app import workcell_review as wc
from orchestrator.state import Mode, OrchestratorState
from test_owner_native_decisions import route
from utils.runtime_paths import current_paths


@pytest.fixture
def draft(monkeypatch, tmp_path):
    state = OrchestratorState(mode=Mode.LIVE, run_id="run", experiment_id="exp", active_goal="compression")
    command = wc.Proposal(pending_id="p", revision="a" * 64, specimens=4)
    view = dict(revision=command.revision, issues=[], size=[50] * 3, preparation_required=True,
                cas_scale={"session_id": "private-session"}, removal={"revision": 7},
                routes=[{"station": "left", "task": "private-task"}, {"station": "right"}])
    reply = NS(name="propose_workcell_schedule", args={"parallel_printers": 2, "first_station": "right"},
               mutate=lambda msg: None)
    previews = []

    async def preview(owner, pending_id):
        assert pending_id == "p"
        previews.append(pending_id)
        return dict(view)

    async def legacy(*, prompt):
        pytest.fail("Native ORC must never retry or downgrade to a text proposal")

    monkeypatch.setattr(wc, "preview", preview)
    module, posts = route("orchestrator", tmp_path, monkeypatch, lambda *_: (reply.name, reply.args),
                          mutate=lambda msg: reply.mutate(msg))
    ctx = module._base
    ctx.paths = current_paths()
    owner = NS(_state=state, _deps=NS(agent_context=ctx), _live_gui_timeout_s=lambda: 2,
               _complete_live_planning_prompt=legacy)
    return NS(owner=owner, command=command, reply=reply, view=view, posts=posts, module=module, previews=previews)


@pytest.mark.asyncio
@pytest.mark.parametrize("specimens,widths", [(1, [1]), (4, [1, 2])])
async def test_only_reviewed_choices_offered_without_approval(draft, specimens, widths):
    draft.command.specimens = specimens
    draft.reply.args["parallel_printers"] = widths[-1]
    result = await wc.propose(draft.owner, draft.command)
    assert result == {"first_station": "right", "parallel_printers": widths[-1]}
    packet, = draft.posts
    tool, = packet["tools"]
    assert tool["function"]["name"] == "propose_workcell_schedule"
    schema = tool["function"]["parameters"]
    assert schema["additionalProperties"] is False and packet["parallel_tool_calls"] is False
    assert set(schema["required"]) == {"parallel_printers", "first_station"}
    assert schema["properties"]["parallel_printers"]["enum"] == widths
    assert schema["properties"]["first_station"]["enum"] == ["left", "right"]
    assert "compression" in json.dumps(packet) and "private-" not in json.dumps(packet)
    assert not hasattr(draft.owner, "_workcell_review") and not hasattr(draft.owner, "_rs_startup_permit")


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["approval", "startup", "station", "width", "boolean", "foreign", "text",
                                  "multiple", "goal", "stop", "stale", "issue"])
async def test_untrusted_or_stale_proposal_is_rejected_once(draft, case):
    if case == "approval":
        draft.reply.args["confirmed"] = True
    elif case == "startup":
        draft.reply.args["prepare_rs"] = True
    elif case == "station":
        draft.reply.args["first_station"] = "unreviewed"
    elif case == "width":
        draft.command.specimens = 1
    elif case == "boolean":
        draft.reply.args["parallel_printers"] = True
    elif case == "foreign":
        draft.reply.name = "prepare_handoff"
    elif case == "text":
        draft.reply.mutate = lambda msg: msg.update(tool_calls=[], content=json.dumps(draft.reply.args))
    elif case == "multiple":
        draft.reply.mutate = lambda msg: msg["tool_calls"].append(dict(msg["tool_calls"][0], id="extra"))
    elif case == "goal":
        draft.reply.mutate = lambda msg: setattr(draft.owner._state, "active_goal", "other")
    elif case == "stop":
        draft.reply.mutate = lambda msg: setattr(draft.owner._state, "stop_requested", True)
    elif case == "stale":
        draft.reply.mutate = lambda msg: draft.view.update(revision="b" * 64)
    elif case == "issue":
        draft.reply.mutate = lambda msg: draft.view.update(issues=["reservation"])
    with pytest.raises(ValueError):
        await wc.propose(draft.owner, draft.command)
    assert len(draft.posts) == 1
    if case in {"station", "width"}:
        assert len(draft.previews) == 1  # Reject impossible arguments before refreshing device evidence.
    assert not hasattr(draft.owner, "_workcell_review") and not hasattr(draft.owner, "_rs_startup_permit")


@pytest.mark.asyncio
async def test_bound_module_deny_cannot_use_installed_allowlist(draft):
    draft.module.harness_settings.allowed_tools = ["defer"]
    draft.owner._deps.agent_context = draft.module
    with pytest.raises(ValueError):
        await wc.propose(draft.owner, draft.command)
    assert not draft.posts


@pytest.mark.asyncio
async def test_missing_installed_module_is_unavailable_not_legacy(draft, tmp_path):
    draft.owner._deps.agent_context.paths = NS(runtime_root=tmp_path)
    with pytest.raises(OSError):
        await wc.propose(draft.owner, draft.command)
    assert not draft.posts
