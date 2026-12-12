import json

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.run_review_routes import review_router
from orchestrator.approval_binding import fingerprint
from utils.run_review import RunReviewRecorder


def layout(run):
    public = dict(schema="live.presentation.v1", source="run", run_id=run, session_id="p",
                  graph_id="g", graph_hash="hash", setup_revision=2, owners=[
                      dict(id="design", module_id="design", version="retired", live_version=None,
                           bindings=[dict(owner="design_agent", role="stage_dispatch", node_id="design", step_id=None)],
                           slots=[], attention=[])], fields=[], coordinates=[], facts={})
    return dict(public, layout_digest=fingerprint(public))


def test_two_runs_do_not_share_layout_or_dynamic_telemetry(tmp_path):
    recorder = RunReviewRecorder(tmp_path, "old")
    app = FastAPI()
    app.include_router(review_router(tmp_path, None))
    with TestClient(app) as client:
        for run in ("first", "second"):
            (tmp_path / run).mkdir()
            view = layout(run)
            digest = view["layout_digest"]
            for active in (True, False):
                recorder.record(dict(run_id=run,event_type="agent_result",agent="design",
                    state={"run_id":run,"loop_count":0},_review_layout=view,
                    _review_facts={"printer.available":active,"printer.physical":True,"api_key":"redact"}))
                point = client.get(f"/api/review/{run}/points/{1 if active else 2:06}").json()
                assert point["layout_digest"] == digest
                assert point["state"]["run_metadata"]["live_presentation_facts"] == {
                    "printer.available":active,"printer.physical":True}
                assert "_review_layout" not in json.dumps(point)
                assert "redact" not in json.dumps(point)
            stored = list((tmp_path / run / "review").glob("layout-*.json"))
            assert len(stored) == 1
            result = client.get(f"/api/review/{run}/layout/{digest}").json()
            assert result["presentation"]["source"] == "recorded"
            assert result["presentation"]["run_id"] == run
            assert result["agents"][0]["id"] == "orchestrator"
            assert "implementation" not in next(a for a in result["agents"] if a["id"] == "design")
            assert client.get(f"/api/review/first/layout/{digest}").status_code == (200 if run=="first" else 404)
        stored[0].write_text(json.dumps({**view, "graph_id":"different"}))
        assert client.get(f"/api/review/second/layout/{digest}").status_code == 404


def test_catalog_observations_survive_compaction_and_recording_without_private_metrics(tmp_path):
    from app.controller import MainController
    view = layout("catalog")
    view.pop("layout_digest")
    view["coordinates"] = [{"key": "spoke_count", "bounds": [8, 24], "unit": "count"}]
    view["layout_digest"] = fingerprint(view)
    original = {"run_id": "catalog", "experiment_evaluations": [
        {"candidate_id": "sample", "objective_score": 5.6, "objective": {"unit": "J/g"},
         "geometry_request": {"parameters": {"spoke_count": 12, "ignored": 234}},
         "metrics": {"private_note": "should not appear"}},
        {"candidate_id": "other", "run_id": "wrong", "parameters": {"spoke_count": 20}}],
        "run_metadata": {"live_presentation_id": view["layout_digest"], "live_presentation": view}}
    live = MainController._compact_planning_state_for_display(original)
    assert live["experiment_evaluations"][0]["parameters"] == {"spoke_count": 12}
    assert live["experiment_evaluations"][0]["objective"]["unit"] == "J/g"
    (tmp_path / "catalog").mkdir()
    recorder = RunReviewRecorder(tmp_path, "old")
    for index, state in enumerate((original, live), 1):
        recorder.record(dict(run_id="catalog", event_type="agent_result", state=state, _review_layout=view))
        point = json.loads((tmp_path / f"catalog/review/{index:06}.json").read_text())
        rows = point["state"]["experiment_evaluations"]
        assert [r["candidate_id"] for r in rows] == ["sample"]
        assert rows[0]["parameters"] == {"spoke_count": 12} and rows[0]["objective_score"] == 5.6
        assert rows[0]["objective"]["unit"] == "J/g" and "private_note" not in json.dumps(rows)


def test_foreign_or_invalid_archive_degrades_to_legacy(tmp_path):
    (tmp_path / "new").mkdir()
    recorder = RunReviewRecorder(tmp_path, "old")
    for view in (layout("old"),{**layout("new"),"url":"https://example.org"}):
        recorder.record(dict(run_id="new",event_type="agent_result",_review_layout=view))
    for point in (tmp_path / "new/review").glob("0*.json"):
        assert "layout_digest" not in point.read_text()
        assert "example.org" not in point.read_text()
