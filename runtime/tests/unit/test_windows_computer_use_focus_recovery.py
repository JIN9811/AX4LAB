"""Verify native focus recovery without emitting desktop input."""

from types import SimpleNamespace

import pytest
from PIL import Image

from Pyautogui_server_for_window.bridge import computer_use_runtime as worker
from tests.unit.test_equipment_computer_use_worker import IDENTITY, policy


@pytest.fixture
def focus_attempt(tmp_path):
    inputs = []
    gui = SimpleNamespace(
        screenshot=lambda **kwargs: Image.new("RGB", (20, 20)),
        hotkey=lambda *keys: inputs.append(keys),
    )

    def native_context():
        return {
            "window_id": "1",
            "window_title": "Demo",
            "window_rect": [0, 0, 20, 20],
            "desktop_rect": [0, 0, 20, 20],
            "focus_rect": [15, 15, 2, 2],
            "dpi": 96,
        }

    server = SimpleNamespace(
        get_pyautogui=lambda: (gui, None),
        RECORDING_MANAGER=SimpleNamespace(status=lambda: {"status": "idle"}),
    )
    adapter = worker.NativeDesktopAdapter(server, native_context=native_context)
    controller = worker.ComputerUseController(tmp_path, adapter, "worker1")
    desktop_policy = policy()
    desktop_policy["targets"]["button"].update(
        actions=["hotkey"], allowed_chords=[["ctrl", "a"]]
    )
    lease = controller.handle("acquire", {**IDENTITY, "policy": desktop_policy}, "principal")
    credentials = {**IDENTITY, "session_id": lease["session_id"], "lease_token": lease["lease_token"]}
    observation = controller.handle("observe", credentials, "principal")["observation"]
    command = {
        "action_id": "action1",
        "observation_id": observation["observation_id"],
        "action": {"type": "hotkey", "target_id": "button", "keys": ["ctrl", "a"]},
    }
    request = {**credentials, **command, "payload_sha256": worker.action_payload_sha256(command)}
    return controller, adapter, credentials, request, inputs


def test_focus_rejection_has_a_no_input_receipt_and_can_release(focus_attempt):
    controller, _, credentials, request, inputs = focus_attempt
    result = controller.handle("act", request, "principal")

    assert result["status"] == "failed"
    assert result["receipt"]["failure_code"] == "focus_outside_target"
    assert result["receipt"]["effect"] == "not_dispatched"
    assert controller.handle("act", request, "principal") == result
    assert not inputs
    assert controller.handle("release", credentials, "principal")["ok"]


@pytest.mark.parametrize(
    ("status", "failure_code", "use_native_adapter", "can_release"),
    [
        ("ambiguous", "focus_outside_target", True, True),
        ("ambiguous", "focus_outside_target", False, False),
        ("ambiguous", "effect_unknown", True, False),
        ("in_progress", "focus_outside_target", True, False),
    ],
)
def test_restart_only_releases_expired_leases_with_proven_pre_input_failure(
    focus_attempt, tmp_path, status, failure_code, use_native_adapter, can_release
):
    controller, adapter, credentials, request, inputs = focus_attempt
    controller.state["actions"]["action1"] = {
        "action_id": "action1",
        "payload_sha256": request["payload_sha256"],
        "session_id": credentials["session_id"],
        "status": status,
        "failure_code": failure_code,
    }
    controller.state["lease"]["expires_at"] = 1
    controller._persist()

    selected_adapter = adapter if use_native_adapter else SimpleNamespace()
    worker.ComputerUseController(tmp_path, selected_adapter, "worker1")
    restarted = worker.ComputerUseController(tmp_path, selected_adapter, "worker1")
    if can_release:
        with restarted.legacy_mutation():
            assert restarted.state["lease"] is None
        receipt = restarted.state["actions"]["action1"]
        assert receipt["status"] == "failed"
        assert receipt["effect"] == "not_dispatched"
    else:
        with pytest.raises(worker.ComputerUseError, match="Desktop is reserved"):
            with restarted.legacy_mutation():
                pytest.fail("Desktop was granted despite an unresolved effect")
        assert restarted.state["actions"]["action1"]["status"] == "ambiguous"
    assert not inputs
