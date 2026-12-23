"""Every owner input remains independently reconstructible and redacted."""
import json
from utils.agent_artifact_archive import _json


def test_large_archive_input_is_lossless_with_secrets_redacted(tmp_path):
    row = {"stage": "계량", "signal": [1., 2.3333333333333335, {"api_KEY": "secret value"}],
           "user_token": "secret value", "notsecret": 5, "active": True}
    checkpoints = {f"owner:{i}": {"payload": row, "status": "consumed"} for i in range(2000)}
    payload = {"state": {"run_metadata": {"orchestrator_checkpoints": checkpoints}},
               "args": ["x"], "kwargs": {"goal": "압축시험"}}
    file = tmp_path / "input.json"
    _json(file, payload)
    actual = file.read_bytes()
    expected = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("secret value", "[REDACTED]")
    assert json.loads(actual) == json.loads(expected)
    assert len(actual) == len(expected.encode())
    assert "secret value" not in actual.decode()
    assert row["user_token"] == "secret value"
    assert not list(tmp_path.glob("*.tmp"))


def test_checkpoint_snapshot_writes_independent_records_with_identical_bytes(tmp_path, monkeypatch):
    from utils import agent_artifact_archive as archive
    checkpoints = {
        f"owner:{i}": {"status": "consumed", "payload": {"score": i * 0.3, "name": "시편\n번호",
                                                        "nested": [{"secret": "no"}], "body": "a" * 8192}}
        for i in range(80)
    }
    checkpoints["approval_token"] = "no"
    metadata = {"early": 10, "orchestrator_checkpoints": checkpoints, "credentials": {"nested": "no"}}
    payload = {"state": {"run_metadata": metadata, "authorization": "no"},
               "args": (), "kwargs": {"note": "fixture", "password": "no", "user_token": "no"}}
    expected = json.dumps(archive._public(payload), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    assert b'"no"' not in expected
    largest = 0
    original = json.dumps

    def measured(*args, **kwargs):
        nonlocal largest
        data = original(*args, **kwargs)
        largest = max(largest, len(data))
        return data

    monkeypatch.setattr(archive.json, "dumps", measured)
    target = tmp_path / "input.json"
    _json(target, payload)
    assert target.read_bytes() == expected
    assert checkpoints["approval_token"] == "no"
    assert largest < len(expected) // 4


def test_failed_later_checkpoint_leaves_previous_archive_intact(tmp_path):
    import pytest

    class BadValue:
        def __str__(self):
            raise RuntimeError("late encoding error")

    target = tmp_path / "input.json"
    target.write_bytes(b"{}")
    data = {"first": {"public": True}, "next": {"row": BadValue()}}
    with pytest.raises(RuntimeError, match="late encoding"):
        _json(target, {"state": {"run_metadata": {"orchestrator_checkpoints": data}}})
    assert target.read_bytes() == b"{}"
    assert list(tmp_path.iterdir()) == [target]


def test_input_preserves_nonstandard_keys_and_hides_normalized_secret_keys(tmp_path):
    from enum import Enum

    class Attribute(str, Enum):
        PASSWORD = "display"

        def __str__(self):
            return "approval_password"

    metadata = {"orchestrator_checkpoints": {1: True, "1": "active", Attribute.PASSWORD: "must-hide"}}
    target = tmp_path / "input.json"
    _json(target, {"state": {"run_metadata": metadata}})
    saved = json.loads(target.read_bytes())
    assert saved["state"]["run_metadata"]["orchestrator_checkpoints"] == {
        "1": "active", "approval_password": "[REDACTED]"}
    assert b"must-hide" not in target.read_bytes()


def _cached_input():
    return {"state": {"run_id": "synthetic-run", "run_metadata": {"orchestrator_checkpoints": {
        "first": {"status": "consumed", "revision": 2, "payload": {
            "labels": ["계량", "design / specimen"], "value": 1.0, "api_key": "never-store-this",
            "nested": {"approval_password": "never-store-this", "passed": True}}},
        "pending": {"status": "prepared", "revision": 2, "payload": {"result": False}},
        "session_token": {"status": "consumed", "revision": 3, "payload": {"other": "never-store-this"}},
    }}}, "args": [42], "kwargs": {}}


def test_cache_reuses_only_matching_consumed_redacted_bytes(tmp_path, monkeypatch):
    import zlib
    from utils import agent_artifact_archive as archive

    payload = _cached_input()
    ledger = payload["state"]["run_metadata"]["orchestrator_checkpoints"]
    cache = {}
    target = tmp_path / "input.json"
    public = archive._public
    visits = []
    expected = lambda: json.dumps(public(payload), ensure_ascii=False, separators=(",", ":")).encode()

    def inspect(value):
        if value is ledger.get("first") or value is ledger.get("pending"):
            visits.append(value["status"])
        return public(value)

    initial = expected()
    monkeypatch.setattr(archive, "_public", inspect)
    _json(target, payload, checkpoint_cache=cache)
    assert target.read_bytes() == initial
    assert visits == ["consumed", "prepared"]
    assert len(cache["rows"]) == 1
    assert all(b"never-store-this" not in zlib.decompress(part) for part in cache["rows"].values())
    visits.clear()
    _json(target, payload, checkpoint_cache=cache)
    assert target.read_bytes() == initial
    assert visits == ["prepared"]
    # Never trust a record ID, revision, equality (1 == True), or a length as a content proof.
    record = ledger["first"]["payload"]
    record["value"] = True
    record["nested"]["passed"] = 1
    record["nested"]["user_token"] = "never-store-this"
    visits.clear()
    _json(target, payload, checkpoint_cache=cache)
    assert visits == ["consumed", "prepared"]
    assert target.read_bytes() != initial and target.read_bytes() == expected()
    assert b"never-store-this" not in target.read_bytes()
    ledger.pop("first")
    _json(target, payload, checkpoint_cache=cache)
    assert not cache["rows"] and "first" not in json.loads(target.read_bytes())["state"]["run_metadata"]["orchestrator_checkpoints"]


def test_checkpoint_cache_is_bounded_and_run_local(tmp_path, monkeypatch):
    from utils import agent_artifact_archive as archive

    cache = {}
    payload = _cached_input()
    target = tmp_path / "input.json"
    _json(target, payload, checkpoint_cache=cache)
    initial = target.read_bytes()
    monkeypatch.setattr(archive, "_INPUT_CACHE_BYTES", 1)
    payload["state"]["run_id"] = "other"
    _json(target, payload, checkpoint_cache=cache)
    assert cache["run_id"] == "other" and not cache["rows"]
    assert target.read_bytes() == initial.replace(b"synthetic-run", b"other")


def test_cache_does_not_publish_a_partial_snapshot_on_late_failure(tmp_path):
    import pytest

    class BadValue:
        def __str__(self):
            raise RuntimeError("unserializable")
    target = tmp_path / "input.json"
    cache = {}
    payload = _cached_input()
    _json(target, payload, checkpoint_cache=cache)
    initial = target.read_bytes()
    before = dict(cache)
    payload["state"]["run_metadata"]["orchestrator_checkpoints"]["last"] = {
        "status": "consumed", "revision": 2, "payload": {"value": BadValue()}}
    with pytest.raises(RuntimeError, match="unserializable"):
        _json(target, payload, checkpoint_cache=cache)
    assert target.read_bytes() == initial and cache == before
    assert list(tmp_path.iterdir()) == [target]



def test_streaming_preserves_the_original_model_dump_order_and_values(tmp_path):
    from datetime import datetime, timezone
    from enum import Enum
    from orchestrator.state import OrchestratorState
    from utils import agent_artifact_archive as archive

    class Status(str, Enum):
        DONE = "done"

    payload = _cached_input()
    metadata = payload["state"]["run_metadata"]
    record = metadata["orchestrator_checkpoints"]["first"]["payload"]
    record.update(day=datetime(2026, 12, 24, tzinfo=timezone.utc), pair=(1, 2), status=Status.DONE,
                  mixed={1: "old", "1": "updated", False: None}, negative_zero=-0.0)
    metadata["later"] = "keep insertion order"
    state = OrchestratorState(run_id="simulation", experiment_id="cycle", run_metadata=metadata)
    cache = {}
    target = tmp_path / "input.json"
    for i in range(3):
        if i == 2:
            record["negative_zero"] = 0.0
            record["new"] = [Status.DONE]
        expected = json.dumps(archive._public({"state": state.model_dump(mode="json")}),
                              separators=(",", ":"), ensure_ascii=False).encode()
        archive._json(target, {"state": archive._input_state(state, cache)}, checkpoint_cache=cache)
        assert target.read_bytes() == expected
        assert "api_key" in record and record["api_key"] == "never-store-this"
        assert type(state.run_metadata["orchestrator_checkpoints"]) is dict


def test_unreadable_checkpoint_cache_never_prevents_archiving(tmp_path):
    cache = {}
    target = tmp_path / "input.json"
    payload = _cached_input()
    _json(target, payload, checkpoint_cache=cache)
    original = target.read_bytes()
    key, = cache["rows"]
    cache["rows"][key] = b"damaged"
    _json(target, payload, checkpoint_cache=cache)
    assert target.read_bytes() == original and cache["rows"][key] != b"damaged"
