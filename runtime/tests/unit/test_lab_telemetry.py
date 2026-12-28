import asyncio
import time
from types import SimpleNamespace

from app.routes.lab_telemetry import PrinterFeed, serial_channels


def test_distinct_printer_samples_are_scoped_and_redacted():
    class Manager:
        config = SimpleNamespace(profiles={
            s: SimpleNamespace(label=s, station=s, profile_id=s, enabled=True, read_only=False)
            for s in ("printer_left", "printer_right")})

        def for_profile(self, p):
            def prepare(options):
                assert options["health_only"] and options["status_only"]
                return {"selected_printer": {"profile_id": p.profile_id}, "connection": {"host": "private"},
                        "mqtt_snapshot": {"ok": True, "cache_age_sec": 0.1, "state_age_sec": 1},
                        "device_screen": {"temperatures": {"nozzle_c": 0 if p.station.endswith("left") else 215},
                                          "progress_panel": {"job_name": "/private/part.3mf"}}}
            return SimpleNamespace(prepare=prepare)

    async def check():
        feed = PrinterFeed(Manager)
        assert feed.read() == {}
        first = feed.task
        feed.read()
        assert feed.task is first
        await first
        rows = feed.read()
        assert "private" not in str(rows)
        assert rows["printer_left"]["nozzle_c"] == 0
        assert rows["printer_right"]["nozzle_c"] == 215
    asyncio.run(check())


def test_no_reading_is_not_a_zero_and_raw_frames_do_not_escape():
    now = time.time()
    owner = SimpleNamespace(profiles=lambda: [
        dict(module_id="cas_mwii_plus", id="a", settings={}),
        dict(module_id="qm_indicator", id="b", settings={})],
        latest=lambda key: {"state": "connected", "measurement": None if key == "a" else {
            "received_at": now, "valid": True, "values": {"load": 0}, "units": {"load": "kgf"}, "raw_hex": "private"}})
    rows = serial_channels(owner)
    assert "channels" not in rows["scale"]
    assert rows["utm"]["channels"]["load"] == {"unit": "kgf", "value": 0}
    assert "private" not in str(rows)
