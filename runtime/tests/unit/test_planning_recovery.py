"""The research checkpoint is a decision fence shared by workers, never an execution receipt."""
import json
import os
from pathlib import Path
from types import SimpleNamespace
import tracemalloc

import pytest

from app import planning_recovery as recovery
from orchestrator.experimental_setup import SetupConflict
from orchestrator.state import Mode


def worker(root, token=None):
    return SimpleNamespace(_deps=SimpleNamespace(run_root=root), _planning_session_id="one-session",
                           _state=SimpleNamespace(mode=Mode.LIVE),
                           _research_checkpoint_token=token)


def test_only_one_holder_can_consume_the_review(tmp_path):
    first = worker(tmp_path)
    recovery._replace(first, "writing")
    recovery._replace(first, "ready")
    late = worker(tmp_path, first._research_checkpoint_token)
    recovery._replace(first, "writing")
    recovery.close_review(first)
    with pytest.raises(SetupConflict):
        recovery._replace(late, "writing")
    with pytest.raises(SetupConflict):
        recovery._replace(first, "writing")
    assert json.loads((tmp_path/recovery.CHECKPOINT).read_text())["status"] == "closed"


def test_interrupted_replace_keeps_the_previously_fenced_turn(tmp_path, monkeypatch):
    c = worker(tmp_path)
    recovery._replace(c, "writing")
    path = tmp_path/recovery.CHECKPOINT
    before = path.read_bytes()
    def interrupt(*_):
        raise OSError("simulated storage interruption")
    monkeypatch.setattr(os,"replace",interrupt)
    with pytest.raises(SetupConflict, match="persist"):
        recovery._replace(c, "ready")
    assert path.read_bytes() == before
    with pytest.raises(SetupConflict, match="interrupted"):
        recovery._replace(worker(tmp_path, c._research_checkpoint_token), "writing")


def test_transcript_restore_retains_only_the_recent_window(tmp_path):
    from hashlib import sha256
    path = tmp_path/"live_planning_transcript.jsonl"
    with path.open("w") as stream:
        for i in range(1000):
            stream.write(json.dumps({"role":"orchestrator", "content":"x"*2048, "transcript_index":i})+"\n")
    with path.open("rb") as stream:
        from collections import deque
        turn = b"".join(deque(stream, maxlen=2))
    record = {"transcript_bytes":path.stat().st_size, "message_total":1000,
              "turn_bytes":len(turn), "turn_sha256":sha256(turn).hexdigest()}
    def measure(fn):
        tracemalloc.start()
        try:
            data = fn()
            return [row["transcript_index"] for row in data[-50:]], tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
    def full():
        with path.open("rb") as stream:
            return [json.loads(line) for line in stream]
    expected, full_peak = measure(full)
    actual, recent_peak = measure(lambda:recovery._recent_transcript(path, record, 50))
    assert actual == expected and actual[0] == 950 and recent_peak < full_peak
    report = {"rows":1000,"retained":50,"payload_bytes":record["transcript_bytes"],
              "full_decode_peak_bytes":full_peak,"bounded_decode_peak_bytes":recent_peak}
    output = Path("/snapshot/.verification")
    if output.is_dir():
        (output/"research-restart-allocations.json").write_text(json.dumps(report))


def test_silent_transcript_append_failure_cannot_release_consent(tmp_path):
    c = worker(tmp_path)
    recovery._replace(c,"writing")
    path = tmp_path/"live_planning_transcript.jsonl"
    path.write_text('{"role":"orchestrator","content":"Earlier answer","transcript_index":0}\n')
    c._planning_transcript_path = lambda:path
    c._planning_messages = [{"role":"operator","content":"Proceed","transcript_index":1},
                            {"role":"orchestrator","content":"Submitting for review","transcript_index":2}]
    c._planning_message_total = 3
    with pytest.raises(SetupConflict, match="transcript"):
        recovery.finish_turn(SimpleNamespace(controller=c), consumed=True)
    assert json.loads((tmp_path/recovery.CHECKPOINT).read_text())["status"] == "writing"


def test_same_size_edit_to_reviewed_turn_is_detected_on_read(tmp_path):
    from hashlib import sha256
    path = tmp_path/"transcript.jsonl"
    original = b'{"role":"operator","content":"68D","transcript_index":0}\n{"role":"orchestrator","content":"Review","transcript_index":1}\n'
    path.write_bytes(original.replace(b"68D",b"95A"))
    record = {"message_total":2, "transcript_bytes":len(original), "turn_bytes":len(original),
              "turn_sha256":sha256(original).hexdigest()}
    with pytest.raises(SetupConflict, match="reviewed turn"):
        recovery._recent_transcript(path, record, 50)
