from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from Pyautogui_server_for_window.bridge import windows_pyautogui_bridge_server as worker
from utils.equipment_skill_workflow import validate_editable_workflow


ACTION = {"action": "hotkey", "keys": ["ctrl", "a"], "verify_selection": True,
          "title": "Input Area", "region": [920, 441, 80, 26]}


@pytest.mark.parametrize("start,end,text,ok", [
    (0, 2, "50", True), (0, 2, "", True), (0, 1, "50", False),
    (1, 2, "50", False), (0, 0xFFFFFFFF, "", False),
])
def test_selection_covers_visible_text_and_empty_numeric_mask(start, end, text, ok):
    assert worker._selection_covers_field(start, end, text) is ok


@pytest.mark.parametrize("rect,ok", [
    ([1191, 247, 226, 28], True), ([1194, 250, 218, 22], True),
    ([1177, 100, 254, 354], False), ([1191, 303, 226, 28], False),
])
def test_native_field_lookup_only_matches_the_declared_control(rect, ok):
    assert worker._native_field_rect_matches(rect, [1194, 250, 218, 22]) is ok


def test_read_native_display_requires_stable_foreground_window(monkeypatch):
    monkeypatch.setattr(worker.COMPUTER_USE, "native_dpi_context", nullcontext)
    states = iter([context(), context(window_id="456")])
    monkeypatch.setattr(worker.COMPUTER_USE, "_windows_context", lambda: next(states))
    monkeypatch.setattr(worker, "_win_region_text", lambda *args: "E-1234567890abcdef", raising=False)
    assert worker._read_native_field("Input Area", [920, 441, 80, 26])["ok"] is False


def test_exact_field_waits_for_the_applied_value_within_a_bounded_timeout(monkeypatch):
    action = {"action": "assert_exact_field", "title": "Input Area", "region": [920, 441, 80, 26],
              "expected_text": "50", "timeout_s": 0.2}
    reads = iter([{"ok": True, "text": "old"}, {"ok": True, "text": "50"}])
    monkeypatch.setattr(worker, "_read_focused_field", lambda *a, **k: next(reads))
    monkeypatch.setattr(worker, "_program_sequence", lambda *args: [action])
    monkeypatch.setattr(worker, "_all_programs", lambda: {})
    monkeypatch.setattr(worker, "_detect_error_popup", lambda *a, **k: (False, ""))
    gui = SimpleNamespace(size=lambda: (1920, 1080), getActiveWindowTitle=lambda: "Input Area")
    result = worker._execute_protocol_sequence_impl(gui, program_id="probe", payload={},
        run_id="probe", specimen_id="probe", trace=[])
    assert result["ok"] is True


def test_color_sensitive_blink_locator_rejects_disabled_grey_text(tmp_path):
    pytest.importorskip("cv2")
    from PIL import Image, ImageDraw
    template = Image.new("RGB", (60, 24), "white")
    ImageDraw.Draw(template).text((4, 4), "START", fill="red")
    path = tmp_path / "lit.png"
    template.save(path)
    grey = template.convert("L").convert("RGB")
    gui = SimpleNamespace(screenshot=lambda: grey)
    attempted, match = worker._best_inline_image_match(gui, [(str(path), {"confidence": .97, "grayscale": False}, 100)])
    assert attempted
    assert match is None
    gui.screenshot = lambda: template
    assert worker._best_inline_image_match(gui, [(str(path), {"confidence": .97, "grayscale": False}, 100)])[1] == (0, 0, 60, 24)


def test_recorded_anchor_cannot_click_outside_the_declared_button_region(tmp_path):
    pytest.importorskip("cv2")
    from PIL import Image, ImageDraw
    template = Image.new('RGB', (20, 20), 'white')
    ImageDraw.Draw(template).rectangle((5, 5, 14, 14), fill='black')
    path = tmp_path / 'button.png'
    template.save(path)
    screen = Image.new('RGB', (100, 30), 'grey')
    screen.paste(template, (70, 0))
    gui = SimpleNamespace(screenshot=lambda: screen)
    attempted, match = worker._best_inline_image_match(gui, [(str(path),
        {'confidence':.97, 'region':[0, 0, 25, 25], 'crop_origin':[70, 0]}, 100)])
    assert attempted
    assert match is None


def test_candidate_cannot_override_the_action_button_region(tmp_path, monkeypatch):
    import base64, hashlib
    from io import BytesIO
    from PIL import Image, ImageDraw
    template = Image.new('RGB', (20, 20), 'white')
    ImageDraw.Draw(template).rectangle((5, 5, 14, 14), fill='black')
    encoded = BytesIO(); template.save(encoded, format='PNG'); raw = encoded.getvalue()
    screen = Image.new('RGB', (100, 30), 'grey'); screen.paste(template, (70, 0))
    monkeypatch.setattr(worker, 'LOCATOR_ROOT', tmp_path)
    gui = SimpleNamespace(screenshot=lambda: screen)
    locator = {'region':[0, 0, 25, 25], 'image_candidates':[{'region':[65, 0, 30, 25],
        'confidence':.97, 'png_base64':base64.b64encode(raw).decode(), 'sha256':hashlib.sha256(raw).hexdigest()}]}
    assert worker._locate_on_screen(gui, locator, run_id='audit', specimen_id='audit') is None


def context(**changes):
    return {"window_id": "123", "window_title": "Input Area", "focus_rect": [924, 445, 72, 18],
            "window_rect": [775, 331, 367, 360], "dpi": 96, **changes}


@pytest.mark.parametrize("changes", [{"title": ""}, {"region": [-1, 0, 1, 1]}, {"keys": ["alt", "f4"]}])
def test_verified_selection_rejects_wrong_chord_or_unbounded_field(changes):
    action = {**ACTION, **changes}
    assert worker._action_parameter_error(action)
    workflow = {"schema": "atr.equipment_skill.v1", "steps": [{"step_id": "select", "action": action}]}
    assert not validate_editable_workflow(workflow)["ok"]


def test_verified_selection_uses_native_field_and_continues_only_after_readback(monkeypatch):
    native_calls = []
    def native(window, *, select_all=False):
        native_calls.append((window, select_all))
        return "50"
    monkeypatch.setattr(worker.COMPUTER_USE, "native_dpi_context", nullcontext)
    monkeypatch.setattr(worker.COMPUTER_USE, "_windows_context", context)
    monkeypatch.setattr(worker, "_win_focused_text", native)
    monkeypatch.setattr(worker, "_program_sequence", lambda *args: [ACTION, {"action": "write", "text": "25"}])
    monkeypatch.setattr(worker, "_all_programs", lambda: {})
    monkeypatch.setattr(worker, "_detect_error_popup", lambda *a, **k: (False, ""))
    writes = []
    gui = SimpleNamespace(hotkey=lambda *a, **k: None, write=lambda text, **k: writes.append(text))
    result = worker._execute_protocol_sequence_impl(gui, program_id="probe", payload={},
        run_id="probe", specimen_id="probe", trace=[])
    assert result["ok"]
    assert native_calls == [("123", True)]
    assert writes == ["25"]


@pytest.mark.parametrize("bad", [context(window_title="Average Input"), context(focus_rect=[1024, 445, 72, 18])])
def test_verified_selection_blocks_before_typing_outside_declared_field(monkeypatch, bad):
    monkeypatch.setattr(worker.COMPUTER_USE, "native_dpi_context", nullcontext)
    monkeypatch.setattr(worker.COMPUTER_USE, "_windows_context", lambda: bad)
    monkeypatch.setattr(worker, "_program_sequence", lambda *args: [ACTION, {"action": "write", "text": "25"}])
    monkeypatch.setattr(worker, "_all_programs", lambda: {})
    monkeypatch.setattr(worker, "_detect_error_popup", lambda *a, **k: (False, ""))
    writes = []
    gui = SimpleNamespace(hotkey=lambda *a, **k: None, write=lambda text, **k: writes.append(text))
    result = worker._execute_protocol_sequence_impl(gui, program_id="probe", payload={},
        run_id="probe", specimen_id="probe", trace=[])
    assert result["ok"] is False
    assert result["failure_code"] == "UI_FIELD_SELECTION_UNCONFIRMED"
    assert writes == []


@pytest.mark.parametrize('frozen', [False, True])
def test_background_update_does_not_reopen_browser(monkeypatch, frozen):
    monkeypatch.setattr(worker.sys, 'frozen', frozen, raising=False)
    monkeypatch.setattr(worker.sys, 'argv', ['bridge', '--port', '8765', '--open-browser'])
    command = worker._restart_command()
    assert '--open-browser' not in command
    assert command[-2:] == ['--port', '8765']
