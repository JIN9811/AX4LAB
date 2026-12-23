"""Exercise the actual chat serializer, including the pending plan follow-up."""
import json
from tests.integration.test_supplied_chat_continuity import FIRST, GOAL, SIZE, chat, lab  # noqa: F401


def test_plan_does_not_prescribe_placement_or_project_private_motion_state(chat):
    _, _, send = chat
    initial, _ = send(FIRST, updates=(GOAL, SIZE))
    repeat, _ = send("왼쪽 425번 미출력 하강부터 그대로 진행해", "start_run")
    for packet in (initial, repeat):
        content = packet["registered_context"]["existing_specimen_intake"]
        assert content["post_print_action"] == "lower_bed" and not content["printing"]
        assert {"home_before_lower", "placement", "empty_bed_confirmed",
                "bed_clear_verified", "printer_motion", "home_flag"}.isdisjoint(content)
        payload = json.dumps(packet)
        for assumption in ("after_stop_wait_for_operator_placement", "if_unhomed_only",
                           "A supplied specimen may already be present", "BAMBU_X2D_HOMING_PATH_UNVERIFIED"):
            assert assumption not in payload


def test_loaded_inputs_accept_review_repeating_one_run_and_saved_values(chat):
    _, d, send = chat
    _, initial = send(FIRST, updates=(GOAL, SIZE), action="collect")
    assert initial["ok"] and d.pending["purpose"] == "provide_inputs"
    before = d.pending["request"]["agreed_inputs"]
    copies = [dict(field=k, value=v, source_quote="기존 계획") for k, v in before.items()]
    copies.append(dict(field="specimen_count", value=1, source_quote="1런"))
    packet, result = send("425번 미출력 하강부터 우리 실험 루프로 1런 돌려.", "start_run", updates=copies)
    assert "execute" not in packet["allowed_actions"]
    assert result["ok"], getattr(d, "last_error", result)
    assert d.pending["purpose"] == "run_review" and d.pending["request"]["agreed_inputs"] == before


def test_supplied_review_does_not_coerce_conflicting_count_or_drop_changed_size(chat):
    _, d, send = chat
    send(FIRST, updates=(GOAL, SIZE), action="collect")
    pending_id = d.pending["pending_id"]
    for text, value in (("2런", 1), ("1런", True), ("1런", 2), ("1런 또는 2런", 1), ("11런", 1)):
        _, result = send(f"425번 미출력 하강부터 {text} 돌려.", "start_run",
                         updates=[dict(field="specimen_count", value=value, source_quote=text)])
        assert not result["ok"] and d.pending["pending_id"] == pending_id
    size = dict(field="specimen_size_mm", value=[45]*3, source_quote="45×45×45 mm")
    _, result = send("425번 미출력 하강, 45×45×45 mm로 바꿔서 1런 진행해.", "start_run",
                     updates=(GOAL, size, dict(field="specimen_count", value=1, source_quote="1런")))
    assert result["ok"] and d.pending["request"]["agreed_inputs"]["specimen_size_mm"] == [45]*3
