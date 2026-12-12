from pathlib import Path

import yaml


def test_bundled_slots_fit_their_owner_and_cannot_cross_subscribe():
    from app.live_slot_registry import ATTENTION, INPUTS, RENDERERS, SUBSCRIPTIONS
    root = Path(__file__).resolve().parents[2] / "graphs/modules"
    for owner, renderers in RENDERERS.items():
        live = yaml.safe_load((root / owner / "ui.yaml").read_text())["ui"]["live"]
        assert {s["renderer"] for s in live["slots"]} == renderers
        assert {(r["checkpoint"], r["view"]) for r in live["attention"]} == ATTENTION[owner]
        for slot in live["slots"]:
            assert slot["id"] == slot["renderer"]
            assert set(slot["inputs"]) <= INPUTS[owner]
            assert set(slot.get("subscriptions", [])) <= SUBSCRIPTIONS.get(owner, set())
    assert "printer.monitor" not in SUBSCRIPTIONS["vision"]
    assert "robot.telemetry" not in SUBSCRIPTIONS["specimen"]
