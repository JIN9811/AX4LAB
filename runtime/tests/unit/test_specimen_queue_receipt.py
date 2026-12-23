"""DeviceJobQueue wraps even refusals. A local job ID is not a printer task."""
from types import SimpleNamespace

import pytest

from agents.specimen.agent import SpecimenMakingAgent
from device_bridges.printer_fleet import bridge, dispatch
from experiments.api import ExperimentRuntime
from experiments.resource_claims import ClaimStore
from mcp_tools.tool_registry import ToolRegistry
from tests.integration.test_supplied_workcell import admitted
from tests.unit.test_bambu_existing_specimen import fleet  # noqa: F401

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("handoff_no_external")]


async def evaluate(fleet):
    state = admitted(fleet)
    agent = SpecimenMakingAgent()
    tools = ToolRegistry()
    tools.register("printer.prepare", lambda p: dispatch.dispatch(fleet, p),
                   device=lambda p: dispatch.admission(fleet, p))
    prepared = await agent._prepare_fabrication_async(state, SimpleNamespace(tools=tools))
    with bridge.printer_run_scope(state, prepared["reviewed_printer"]):
        response = ExperimentRuntime(tools).evaluate(prepared["evaluation_payload"])

    def finalize():
        return agent._finalize_fabrication(state, prepared, dict(
            specimen_decision={"status": "executed"}, experiment_response=response))

    return response, finalize


async def test_queue_refusal_preserves_failure_and_claim_outcome(fleet):
    fleet.bed_clear_memory().path.unlink()
    fleet.mqtt_client.home_flag = 3  # Partial axis report still refuses before dispatch.
    evaluation, finalize = await evaluate(fleet)
    response = evaluation["bridge_result"]
    assert evaluation["job"]["status"] == "blocked"
    assert evaluation["job"]["job_id"] == response["job_id"]
    assert not fleet.mqtt_client.command
    assignment = response["device_assignment"]
    assert not ClaimStore(fleet.memory_root).busy(assignment["resource"], assignment["station"])
    result = finalize()
    assert not result.success and not result.data.get("handoff_packet")
    assert result.data["failure_code"] == "BAMBU_X2D_HOMING_UNVERIFIED"
    item = result.data["specimen_result"]
    assert item["printer_prepare_status"] == "not_dispatched"
    assert item["tool_result"]["dispatch_receipt"] == {"not_dispatched": True, "task_id": None}
    assert item["experiment_evaluation"]["job"] == evaluation["job"]


@pytest.mark.parametrize("conflict", ["receipt_absent", "task", "publication", "wrong_run", "start"])
async def test_queue_failure_does_not_prove_no_send(fleet, conflict):
    fleet.bed_clear_memory().path.unlink()
    fleet.mqtt_client.home_flag = 3  # Partial axis report still refuses before dispatch.
    evaluation, finalize = await evaluate(fleet)
    response = evaluation["bridge_result"]
    if conflict == "receipt_absent":
        response.pop("dispatch_receipt", None)
    elif conflict == "task":
        response["dispatch_receipt"]["task_id"] = "123"
    elif conflict == "publication":
        response["published"] = True
    elif conflict == "wrong_run":
        response["device_assignment"]["action"]["run_id"] = "other"
    else:
        response["print_result"] = {"published": True, "post_publish_status": {"status": "unknown"}}
    with pytest.raises(RuntimeError, match="printer.prepare failed"):
        finalize()


async def test_published_job_is_not_a_refusal(fleet):
    evaluation, finalize = await evaluate(fleet)
    response = evaluation["bridge_result"]
    assert response["print_result"]["published"] and "dispatch_receipt" not in response
    assert fleet.mqtt_client.command and finalize().success
