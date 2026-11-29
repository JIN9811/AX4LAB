from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.feedback_repair import _attempt_path, _findings, _reserve


def test_completed_author_issues_keep_literal_indices_and_do_not_choose_a_new_path():
    fixture = Path(__file__).parent / "fixtures" / "rejected_feedback_semantics.json"
    raw = json.loads(json.loads(fixture.read_bytes())["rejected"])
    snapshot = deepcopy(raw)
    packet = {"source_tables":{"vision":[]}, "findings":[{"source":"vision","code":"phase_signals_missing"}]}
    issues = _findings(packet, raw)
    by_code = {r["code"]:r for r in issues}
    assert by_code["unknown_visit"]["unresolved_indices"] == list(range(16, 26))
    assert by_code["unknown_visit"]["declared_visits"] == 16
    assert by_code["observation_consumer_is_origin"]["field"] == "cycle.consumer"
    assert by_code["unaddressed_review_finding"] == {"code":"unaddressed_review_finding","source":"vision",
                                                    "finding":"phase_signals_missing"}
    assert by_code["repeated_source"]["sources"] == ["bo"]
    assert by_code["unknown_fallback_row"]["source"]=="bo"
    assert raw == snapshot and not _findings(packet, {"kind":"clarify","question":"Please specify the observation."})


def test_exclusive_reservation_survives_reopen_and_truncated_write(tmp_path):
    def reopened(session):
        return SimpleNamespace(_planning_session_id=session, _state=SimpleNamespace(run_id="run-1"),
            _planning_pending_request=lambda:{"pending_id":"pending-1"},
            _planning_transcript_path=lambda:tmp_path/session/"transcript.jsonl")
    packet={"base":{"parent_digest":"p","request_digest":"answer","inputs_digest":"input","effective_digest":"rev"}}
    path=_attempt_path(reopened("first"),packet)
    _reserve(path, {"provider_text":"original"})
    assert json.loads(path.read_bytes())["initial_rejection"]["provider_text"] == "original"
    assert _attempt_path(reopened("first"),packet)==path
    with pytest.raises(ValueError, match="already"):
        _reserve(path, {})
    path.write_bytes(b'{"incomplete"')
    with pytest.raises(ValueError, match="already"):
        _reserve(path, {})
    assert _attempt_path(reopened("first"),{"base":{**packet["base"],"request_digest":"other"}})!=path
    assert _attempt_path(reopened("second"),packet)!=path
