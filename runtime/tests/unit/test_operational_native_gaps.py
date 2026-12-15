"""Equipment branches outside the stacked workflow, with synthetic I/O only."""
import json
from types import SimpleNamespace

import pytest
import httpx

from agents.equipment.agent import LabEquipmentAgent
from agents.equipment.computer_use import run_computer_use
from backends.llm_backend import LLMImageInput
from test_equipment_agent import _state
from test_equipment_computer_use_runner import harness
from test_owner_native_decisions import route
from utils.equipment_skill_runtime import SkillContractError


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["accept", "operator", "changed", "stop", "forged", "text", "extra", "unlisted",
                                  "changed_after_catalog", "missing_catalog"])
async def test_program_selection_binds_configured_plan_before_any_tool(tmp_path, monkeypatch, case):
    state = _state()
    tools = SimpleNamespace(list_tools=lambda: list(LabEquipmentAgent._PYAUTOGUI_TOOLS))
    calls = []

    async def dispatch(ctx, tool, payload, **kwargs):
        calls.append(tool)
        if case in {"changed_after_catalog", "missing_catalog"}:
            if tool.endswith(".health"):
                return {"ok": True}
            if tool.endswith(".list_programs"):
                if case == "changed_after_catalog":
                    state.current_experiment_spec["equipment_sequence"] = [{"action": "wait", "seconds": 3}]
                    return {"ok": True, "programs": [{"program_id": "program1"}]}
                return {"ok": True, "programs": []}
        # A failed health probe must still stop the registered program.
        return {"ok": False, "status": "blocked", "failure_code": "FIXTURE_UNAVAILABLE"}

    def choose(offered, step):
        name = "execute_configured_program" if case != "operator" else "request_operator"
        props = offered.get(name, {}).get("properties", {})
        args = {key: field["enum"][0] for key, field in props.items() if "enum" in field}
        if case == "forged":
            args["program_id"] = "program2"
        if case == "extra":
            args["sequence"] = []
        if case == "changed":
            state.current_experiment_spec["equipment_program_id"] = "program2"
        if case == "stop":
            state.stop_requested = True
        return name, dict(args, reason="Checked profile.", evidence_refs=["task:configured", "program:configured"])

    def mutate(msg):
        if case == "text":
            msg.update(content=json.dumps({"calls": [{"tool": "equipment.pyautogui.run"}]}), tool_calls=[])

    def configure(module):
        if case == "unlisted":
            module["harness"]["allowed_tools"] = ["request_operator"]

    ctx, posts = route("equipment", tmp_path, monkeypatch, choose, edit=configure, state=state, tools=tools, mutate=mutate)
    agent = LabEquipmentAgent()
    monkeypatch.setattr(LabEquipmentAgent, "_RUNTIME_ROOT", tmp_path / "runtime")
    monkeypatch.setattr(agent, "_call_tool", dispatch)
    result = await agent._run_task(state, ctx)
    assert len(posts) == 1 and "tools" in posts[0] and "response_format" not in posts[0]
    defs = {fn["function"]["name"]: fn["function"]["parameters"] for fn in posts[0]["tools"]}
    assert set(defs) == ({"request_operator"} if case == "unlisted" else {"execute_configured_program", "request_operator"})
    if case == "accept":
        assert defs["execute_configured_program"]["properties"]["program_id"]["enum"] == ["program1"]
        assert calls == ["equipment.pyautogui.health"]
        assert result.data["tool_plan"][-1]["payload"]["program_id"] == "program1"
    elif case in {"changed_after_catalog", "missing_catalog"}:
        assert calls == ["equipment.pyautogui.health", "equipment.pyautogui.list_programs"]
    else:
        assert not calls
        assert result.data["failure_code"] == "EQUIPMENT_REVIEW_REQUIRED"
    assert not result.success and result.data["equipment_runtime_execution"]["lifecycle"] == "BLOCKED"


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["valid", "unoffered", "extra", "text"])
async def test_recovery_uses_only_exception_operations_and_pinned_model(tmp_path, monkeypatch, case):
    def choose(offered, step):
        args = {"seconds": 1, "visible_state": "Spinner has gone", "confidence": 0.9}
        if case == "extra":
            args["action"] = "click"
        return ("skill_recover_press" if case == "unoffered" else "skill_recover_wait"), args

    def mutate(msg):
        if case == "text":
            msg.update(content="{}", tool_calls=[])

    ctx, posts = route("equipment", tmp_path, monkeypatch, choose, mutate=mutate)
    decision = LabEquipmentAgent()._selected_skill_recovery_decision(
        ctx, model_snapshot={"provider": "vllm", "model": "endpoint:alpha"},
        exception={"allowed_recovery_operations": ["wait"]},
        images=[LLMImageInput(data=b"fixture", mime_type="image/png")])
    if case == "valid":
        result = await decision
        assert result["operation"] == "wait" and result["payload"] == {"seconds": 1}
    else:
        with pytest.raises(SkillContractError):
            await decision
    assert len(posts) == 1 and "response_format" not in posts[0]
    assert {t["function"]["name"] for t in posts[0]["tools"]} == {"skill_recover_wait", "request_operator"}
    assert posts[0]["metadata"]["harness_budget"]["reserved_image_tokens"] == 4096


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["valid", "text", "stale", "changed_kind"])
async def test_computer_use_native_still_requires_fresh_observation_and_worker_verification(tmp_path, monkeypatch, case):
    from graphs import load_module_config
    from pathlib import Path

    def choose(prompt):
        args = {"observation_id": prompt["observation"]["observation_id"], "reason": "Ready for verification."}
        if case == "stale":
            args["observation_id"] = "old"
        if case == "changed_kind":
            args["kind"] = "act"
        if case == "text":
            return "complete"
        call = {"id": "g1", "type": "function", "function": {"name": "gui_complete", "arguments": json.dumps(args)}}
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": None,
            "tool_calls": [call]}, "finish_reason": "tool_calls"}]})

    fixture = harness(tmp_path, monkeypatch, [choose])
    module = load_module_config(Path(__file__).resolve().parents[2] / "graphs/modules/equipment/module.yaml")
    fixture.ctx.owner_decision_settings = lambda owner: module.harness
    result = await run_computer_use(**fixture.args)
    assert len(fixture.prompts) == 1
    payload = fixture.prompts[0][0]
    assert "response_format" not in payload and payload["parallel_tool_calls"] is False
    assert {t["function"]["name"] for t in payload["tools"]} == {"gui_act", "gui_wait", "gui_complete", "gui_needs_operator"}
    assert result["ok"] is (case == "valid")
    assert [op for op, _ in fixture.calls] == ["acquire", "observe", *(["verify"] if case == "valid" else []), "release"]
    assert fixture.desktop.effects == 0
