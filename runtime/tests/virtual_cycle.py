"""Virtual workcell used by closed-loop and replay regression checks."""
# Initialize numerical dependencies before the scoped external-effect denial.
# threadpoolctl resolves libc with the read-only ldconfig query on first use.
# Keep that discovery outside the run; process/network denial remains active
# for every agent and device boundary during the actual test.
import torch  # noqa: F401
import botorch  # noqa: F401
from threadpoolctl import threadpool_info
threadpool_info()

from app.bootstrap import load_runtime
from agents.design.agent import DesignAgent
from utils.test_mode_execution_profiles import TestModeExecutionProfileStore
from device_bridges.lerobot_bridge import LeRobotBridge

def virtual_controller(monkeypatch, tmp_path, cycle_count):
    # Exercise the production graph and agents with explicit virtual boundaries.
    # An absent disposal policy intentionally requires operator clearance.
    original_design_payload = DesignAgent._finalize_design_payload
    original_design_async = DesignAgent._finalize_design_payload_async

    def virtualize(payload):
        payload["experiment_spec"].pop("execution_policy", None)
        payload["experiment_spec"]["ejection"] = {"enabled": True, "allow_ejection": True}
        payload["experiment_spec"]["printer_test_path"] = "virtual_bridge"
        payload["experiment_spec"]["test_printer_transport"] = "virtual"
        payload["experiment_spec"] = controller._apply_specimen_printer_choice_to_spec(
            payload["experiment_spec"], "virtual_bridge")
        return payload

    def virtual_design_payload(self, *args, **kwargs):
        return virtualize(original_design_payload(self, *args, **kwargs))

    async def virtual_design_async(self, *args, **kwargs):
        return virtualize(await original_design_async(self, *args, **kwargs))

    monkeypatch.setattr(DesignAgent, "_finalize_design_payload", virtual_design_payload)
    monkeypatch.setattr(DesignAgent, "_finalize_design_payload_async", virtual_design_async)
    def virtual_post_place_telemetry(_bridge: LeRobotBridge, session: dict[str, object]) -> dict[str, object]:
        session_id = str(session.get("session_id") or "test-rollout")
        packet = {
            "schema": "atr.robot_joint_telemetry.v1",
            "type": "joint_sample",
            "session_id": session_id,
            "sequence": 2,
            "actual_source": {"source": "virtual_controller_fixture"},
            "target_source": {"source": "virtual_controller_fixture"},
            "motion_state": {
                "measured": {"base_state": "home", "gripper_state": "idle", "home_gate": {"passed": True}},
                "policy": {"base_state": "home", "gripper_state": "idle", "home_gate": {"passed": True}},
            },
        }
        return {
            "joint_telemetry": {
                "schema": "atr.robot_joint_telemetry.v1",
                "status": "available",
                "session_id": session_id,
                "log_path": "virtual://controller-test-rollout",
                "packet": packet,
            },
            "post_place_interlock": {
                "schema": "post_place_interlock.v1",
                "session_id": session_id,
                "ungrasping_seen": True,
                "ungrasping_sequence": 1,
                "measured_base_state": "home",
                "measured_gripper_state": "idle",
                "home_gate_passed": True,
                "home_after_ungrasping": True,
                "ready_for_utm_snapshot": True,
                "latest_sequence": 2,
            },
        }

    monkeypatch.setattr(LeRobotBridge, "_rollout_joint_telemetry_contract", virtual_post_place_telemetry)
    controller = load_runtime()
    controller._test_mode_execution_profiles_path = tmp_path / "test-cycles.json"
    store = TestModeExecutionProfileStore(controller._test_mode_execution_profiles_path)
    store.save_profile("virtual_bridge", store.snapshot()["profiles"]["virtual_bridge"],
                       expected_revision=0, total_cycles=cycle_count)
    return controller
