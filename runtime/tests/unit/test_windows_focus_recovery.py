"""Focus recovery never substitutes key presses or equipment-control clicks."""
from types import SimpleNamespace
import json
import threading
from urllib.request import Request, urlopen
from urllib.error import HTTPError

import pytest

from test_windows_pyautogui_bridge_server_helper import _load_helper_module


class FocusDesktop:
    def __init__(self):
        self.current = 99
        self.identity = (42, "압축시험 시험화면")
        self.disabled = False
        self.hung = False
        self.minimized = False
        self.recover_calls = 0
        self.restores = 0
        self.allow_recovery = True

    def snapshot(self, hwnd):
        return {"pid": self.identity[0], "title": self.identity[1], "enabled": not self.disabled,
                "hung": self.hung, "visible": True, "minimized": self.minimized}

    def foreground(self):
        return self.current

    def restore(self, hwnd):
        self.restores += 1
        self.minimized = False

    def recover(self, hwnd):
        self.recover_calls += 1
        if self.allow_recovery:
            self.current = hwnd


@pytest.fixture
def focus(monkeypatch):
    module = _load_helper_module()
    desktop = FocusDesktop()
    monkeypatch.setattr(module.time, "sleep", lambda _: None)
    return module, desktop


def test_activation_exception_recovers_and_verifies_native_foreground(focus):
    module, desktop = focus
    def refused():
        raise OSError(5, "foreground activation denied")
    window = SimpleNamespace(_hWnd=7, activate=refused)
    details = {}
    assert module._activate_windows_window(window, details, api=desktop)
    assert desktop.current == 7
    assert desktop.recover_calls == 1
    assert details["method"] == "native_recovery"
    assert "foreground activation denied" in details["activation_error"]
    assert details["verified"] is True


def test_silent_activation_failure_does_not_claim_success(focus):
    module, desktop = focus
    desktop.allow_recovery = False
    details = {}
    assert not module._activate_windows_window(SimpleNamespace(_hWnd=7, activate=lambda: None), details, api=desktop)
    assert desktop.recover_calls == 2
    assert details["verified"] is False
    assert details["foreground_hwnd"] == 99


def test_already_foreground_does_not_steal_control_again(focus):
    module, desktop = focus
    desktop.current = 7
    def forbidden():
        raise AssertionError("already focused")
    assert module._activate_windows_window(SimpleNamespace(_hWnd=7, activate=forbidden), {}, api=desktop)
    assert desktop.recover_calls == 0


@pytest.mark.parametrize("flag", ["disabled", "hung"])
def test_modal_or_unresponsive_window_is_not_forced(focus, flag):
    module, desktop = focus
    setattr(desktop, flag, True)
    def forbidden():
        raise AssertionError("blocked target must not be activated")
    assert not module._activate_windows_window(SimpleNamespace(_hWnd=7, activate=forbidden), {}, api=desktop)
    assert desktop.recover_calls == 0


def test_changed_window_identity_blocks_recovery(focus):
    module, desktop = focus
    def replaced():
        desktop.identity = (999, "Different application")
    assert not module._activate_windows_window(SimpleNamespace(_hWnd=7, activate=replaced), {}, api=desktop)
    assert desktop.recover_calls == 0


def test_minimized_window_restored_without_clicking(focus):
    module, desktop = focus
    desktop.minimized = True
    assert module._activate_windows_window(SimpleNamespace(_hWnd=7, activate=lambda: None), {}, api=desktop)
    assert desktop.restores == 1


def test_native_input_attachments_are_removed_on_failure(focus):
    module, _ = focus
    calls = []
    def attach(a, b, enabled):
        calls.append((a, b, enabled))
        return 1
    def denied(hwnd):
        raise OSError("activation failed")
    api = module._WindowsFocusAPI.__new__(module._WindowsFocusAPI)
    api.user = SimpleNamespace(AttachThreadInput=attach, BringWindowToTop=denied)
    api.kernel = SimpleNamespace(GetCurrentThreadId=lambda: 10)
    api.foreground = lambda: 99
    api.thread_id = lambda hwnd: {99: 20, 7: 30}[hwnd]
    with pytest.raises(OSError):
        api.recover(7)
    assert calls == [(10, 20, True), (10, 30, True), (10, 30, False), (10, 20, False)]


def test_found_but_unfocusable_is_not_reported_as_missing(monkeypatch):
    module = _load_helper_module()
    window = SimpleNamespace(title="QM")
    gui = SimpleNamespace(getWindowsWithTitle=lambda _: [window])
    monkeypatch.setattr(module, "_activate_window", lambda window, diagnostics=None: False)
    trace = []
    result = module._execute_protocol_sequence(gui, program_id="focus-probe", payload={
        "sequence": [{"action": "focus_window", "title": "QM", "required": True}]},
        run_id="focus-test", specimen_id="none", trace=trace)
    assert result["failure_code"] == "PYAUTOGUI_WINDOW_FOCUS_FAILED"
    assert "activation failed" in result["message"]


def test_focus_probe_rejects_injected_equipment_actions():
    module = _load_helper_module()
    assert module._window_focus_response({"title": "QM", "sequence": [{"action": "click"}]})["ok"] is False


def test_focus_endpoint_requires_auth_and_uses_shared_recovery(monkeypatch, tmp_path):
    monkeypatch.setenv("WINDOWS_PYAUTOGUI_BRIDGE_ARTIFACT_ROOT", str(tmp_path))
    module = _load_helper_module()
    module.TOKEN = "focus-test-token"
    seen = []
    denied = threading.Event()
    release = threading.Event()
    original_send = module.Handler._send

    def delay_denied_response(self, status, data):
        original_send(self, status, data)
        if status == 401:
            # Response headers can reach the client before this thread exits.
            denied.set()
            release.wait(timeout=10)

    monkeypatch.setattr(module.Handler, "_send", delay_denied_response)
    monkeypatch.setattr(module, "_load_pyautogui", lambda: (object(), ""))
    def focus(gui, action, payload, program):
        seen.append(action)
        return True, "verified exact target"
    monkeypatch.setattr(module, "_focus_window", focus)
    server = module.ThreadingHTTPServer(("127.0.0.1", 0), module.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    endpoint = f"http://127.0.0.1:{server.server_port}/window/focus"
    headers = {"Content-Type": "application/json"}
    try:
        with pytest.raises(HTTPError) as error:
            urlopen(Request(endpoint, data=b'{"title":"QM"}', headers=headers), timeout=5)
        assert error.value.code == 401
        error.value.close()
        assert denied.wait(timeout=5)
        assert not seen
        headers["X-Bridge-Token"] = module.TOKEN
        with urlopen(Request(endpoint, data=b'{"title":"QM"}', headers=headers), timeout=5) as response:
            result = json.load(response)
        assert result["ok"] and result["equipment_actions"] == 0
        assert seen == [{"title": "QM"}]
        assert module.Handler._is_local_setup_path("/window/focus", "POST") is False
        with module._DESKTOP_INPUT_LOCK:
            with pytest.raises(HTTPError) as busy:
                urlopen(Request(endpoint, data=b'{"title":"QM"}', headers=headers), timeout=5)
            assert busy.value.code == 409
            assert json.load(busy.value)["failure_code"] == "PYAUTOGUI_WORKER_BUSY"
        assert seen == [{"title": "QM"}]
    finally:
        release.set()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
