"""Synthetic installed specialist. No config import or device is involved."""
from types import SimpleNamespace

import pytest
from pydantic import BaseModel, ConfigDict, Field

from agents.base_agent import AgentContext
from agents.harness.owner_lifecycle import _admission_revision
from agents.harness.owner_decision import OwnerDecision
from agents.module_contract import AgentModule, OwnerContract
from agents import module_discovery
from policies.validation_policy import validate_bound_output


class Sample(BaseModel):
    model_config = ConfigDict(extra="forbid")
    window_ms: int = Field(ge=1, le=500)


@pytest.fixture
def installed(monkeypatch):
    declaration = AgentModule("metric", "metric_agent", "1", object, "{}",
        owner=OwnerContract(metadata=("window",), state_fields=("latest_analysis",),
            native_inputs=(("select_window", Sample),),
            validate_result=lambda data: data.get("verified") is True))
    monkeypatch.setattr(module_discovery, "installed_contracts", lambda: {"metric": declaration.owner})
    return declaration


def test_installed_fields_change_revision_and_bind_standalone(installed, monkeypatch, tmp_path):
    state = SimpleNamespace(run_metadata={"window": 1})
    before = _admission_revision("metric", state)
    state.run_metadata["other"] = 2
    assert _admission_revision("metric", state) == before
    state.run_metadata["window"] += 1
    assert _admission_revision("metric", state) != before
    ctx = SimpleNamespace(paths=SimpleNamespace(runtime_root=tmp_path))
    monkeypatch.setattr("graphs.load_module_config", lambda path: SimpleNamespace(id=path.parent.name, harness="bound"))
    assert AgentContext.owner_decision_settings(ctx, "metric") == "bound"
    with pytest.raises(ValueError):
        AgentContext.owner_decision_settings(ctx, "../metric")


def test_owner_typed_wire_and_response(installed):
    settings = SimpleNamespace(enabled=True, tool_protocol="native", allowed_tools=("select_window",))
    ctx = SimpleNamespace(owner_decision_settings=lambda _: settings)
    decision = OwnerDecision(ctx, "metric", "analysis")
    request, mapping = decision._native_request({"select_window": {"window_ms": None}}, None, False, False)
    assert mapping == {"select_window": "select_window"}
    assert request.tools[0]["function"]["parameters"]["properties"]["window_ms"]["maximum"] == 500
    for invalid in (501, True, "5"):
        with pytest.raises(ValueError):
            installed.owner.check_arguments("select_window", {"window_ms": invalid})
    installed.owner.check_arguments("select_window", {"window_ms": 10})
    with pytest.raises(ValueError):
        decision._native_request({"select_window": {"rogue": None}}, None, False, False)


def test_output_bound_to_actual_agent_and_cannot_relax_existing_checks(installed):
    registry = SimpleNamespace(module_for_agent=lambda _: installed)
    validate = lambda stage, data: validate_bound_output(registry, "metric_agent", data, stage=stage)[0]
    assert validate("metric", {"verified": True})
    assert not validate("metric", {"verified": 1})
    assert not validate("design", {"verified": True})
    with pytest.raises(ValueError):
        OwnerContract(native_inputs=(("dup", Sample), ("dup", Sample)))
