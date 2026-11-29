"""Read a sealed pre-authored Gyroid draft through the current Runtime IDE and recovery contracts."""

import json
import os
from dataclasses import replace
from pathlib import Path

import httpx
import pytest


STUDY = "E-INSPECT-CAMPAIGN-001"
GRAPH = "atr_closed_loop"
REQUEST = "전에 했던 유닛셀 최적화를 먼저 해. 이전 조건으로 실험 경로를 설계해 줘."

# Independently authored response fixture. No production graph-building code consumes this itinerary.
PURPOSES = {
    "idle": "연구 범위와 이전 Gyroid 기록을 확인한다.",
    "design": "30 mm 정육면체에서 셀 크기와 벽 두께를 선택한다.",
    "specimen": "시편별 슬라이스 추정 질량(g)과 설계 파일을 연결한다.",
    "vision": "시편 상태와 장착 확인이 필요한 경로를 구분한다.",
    "manipulation": "시편 이송 후 장착 확인으로 돌아간다.",
    "equipment": "초기 높이 30 mm의 절반인 15 mm까지 압축 곡선을 얻는다.",
    "analysis": "0–15 mm 압축 일을 J로 환산하고 같은 시편의 슬라이서 질량으로 나눈다.",
    "knowledge": "시편별 SEA와 곡선 품질을 같은 설계에 기록한다.",
    "bo": "셀 크기 6–9 mm, 벽 두께 0.6–0.9 mm 안에서 다음 후보를 제안한다.",
    "guardian": "중단 조건과 다음 반복의 승인 상태를 확인한다.",
    "complete": "종료 결정을 기록한다.",
}
CONNECTIONS = [
    ("idle", "design", "설계 범위를 확인한 뒤 후보를 구성한다."),
    ("design", "specimen", "선택한 형상의 시편 파일을 준비한다."),
    ("specimen", "vision", "시편과 슬라이스 기록의 연결을 확인한다."),
    ("vision", "equipment", "장착 검증을 통과한 시편의 압축 경로다."),
    ("manipulation", "vision", "이송한 시편의 위치를 다시 검증한다."),
    ("equipment", "analysis", "힘·변위 곡선으로 압축 일을 계산한다."),
    ("analysis", "knowledge", "계산한 SEA와 질량 출처를 보존한다."),
    ("knowledge", "bo", "품질 정보를 포함한 관측을 검토한다."),
    ("bo", "guardian", "추천 후보와 반복 조건을 검토한다."),
    ("guardian", "design", "계속 조건을 만족하는 경우 다음 설계를 검토한다."),
]


@pytest.mark.asyncio
@pytest.mark.usefixtures("handoff_no_external")
async def test_existing_gyroid_study_reaches_native_editor_without_execution(monkeypatch, tmp_path):
    from agents.base_agent import AgentContext
    from app import main
    from app.controller import MainController

    deps = main.controller._deps
    paths = replace(deps.paths, run_root=tmp_path / "runs")
    controller = MainController(replace(deps, run_root=paths.run_root, paths=paths))
    monkeypatch.setattr(main, "controller", controller)
    controller.prepare_live_gui()
    session = controller._planning_session_id
    from app import planning_recovery
    from app.planning_dialogue import dialogue_for
    from app.route_authoring import build_draft, inventory
    from orchestrator.approval_binding import fingerprint

    def forbidden(*args, **kwargs):
        pytest.fail("Reading a saved review attempted inference or execution.")

    monkeypatch.setattr(AgentContext, "complete", forbidden)
    for name in ("_plc_service_start_rejection", "_handoff_planning_to_design", "_run_test_mode_planning"):
        monkeypatch.setattr(controller, name, forbidden)

    # Recreate the saved contract of the pre-existing 18-action review in a disposable session.
    itinerary = ("idle", "design", "specimen", "vision", "equipment", "analysis", "knowledge", "bo", "guardian", "complete")
    actions = [{"op": "add_node", "stage": stage, "purpose": PURPOSES[stage]}
               for stage in ("design", "specimen", "vision", "manipulation", "equipment", "analysis", "knowledge", "bo")]
    actions.extend({"op": "connect", "source": a, "target": b, "reason": why} for a, b, why in CONNECTIONS)
    raw = {
        "kind": "plan", "language": "ko", "graph_id": GRAPH, "study_id": STUDY,
        "summary": "기존 Gyroid 유닛셀 실험의 슬라이서 질량 기준 SEA를 검토합니다.",
        "steps": [{"stage": stage, "purpose": PURPOSES[stage]} for stage in itinerary],
        "protocol": {
            "question": "셀 크기와 벽 두께가 초기 높이 50%까지의 SEA에 어떤 영향을 주는가?",
            "factors": ["cell_size_mm", "wall_thickness_mm"],
            "comparison": "30 mm 정육면체에서 셀 크기와 벽 두께를 비교한다.",
            "endpoints": [{"metric": "specific_energy_absorption_j_per_g", "unit": "J/g", "stage": "analysis",
                           "method": "slicer_mass_loading_work_50pct.v1"}],
            "sampling": "같은 시편의 슬라이서 질량과 0–15 mm 압축 곡선을 사용한다.",
            "replicates": None, "limitations": ["공개 기록에는 조건별 독립 반복 수가 없다."],
        },
        "graph_edit": {"title": "Gyroid 유닛셀 최적화 · 50% 압축 SEA", "actions": actions},
    }
    configs, context, owners = inventory(controller)
    model = "recorded-gyroid-designer"
    draft = build_draft(controller, raw, configs, context, owners, None, "initial_request", model)
    # Digests from the archived offline native editor capture verify original template and edit identities.
    assert draft["ide_edit"]["base_digest"] == "a7a8eef68e8caaa3d581845fffd9b6988dc6df76ae003ac58431d5f5719a802c"
    assert draft["ide_edit"]["graph_digest"] == "2a945859a46729e843e5738dd5fa44ef8a32d5289824ee1d55d1558793966a8b"
    draft["ide_edit"]["model"] = model
    draft.update(run_id=controller._state.run_id, session_id=session, setup_revision=controller._setup_store().revision())
    draft["digest"] = fingerprint(draft)
    dialogue = dialogue_for(controller)
    assert planning_recovery.start_turn(dialogue)
    controller._record_planning_message({"role": "operator", "content": REQUEST, "conversation_input": True})
    await controller._append_planning_message({"role": "orchestrator", "content": draft["summary"], "ok": True,
                                               "route_design_digest": draft["digest"]})
    dialogue.language = "ko"
    dialogue.pending = {"kind": "conversation", "purpose": "route_design", "pending_id": "fixture-old-gyroid",
                        "description": draft["summary"], "request": {"draft": draft}}
    await controller.emit_runtime_event(event_type="route_design_recorded", message="Offline saved review.",
                                        payload={"status": "proposed", "session_id": session,
                                                 "revision": draft["revision"], "digest": draft["digest"]})
    planning_recovery.finish_turn(dialogue, consumed=False)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://fixture") as client:
        baseline = (await client.get("/api/graphs/" + GRAPH)).json()
        assert "authored_graph" not in draft
        assert draft["study_reference"]["history"]["parameter_bounds_mm"]["cell_size_mm"] == [6, 9]
        assert draft["study_reference"]["study_id"] == STUDY
        assert draft["protocol"]["endpoints"][0]["binding"] == "registered_study_protocol"
        assert draft["protocol"]["endpoints"][0]["parameters"]["mass_source"] == "slicer"
        assert draft["protocol"]["replicates"] is None and draft["protocol_holds"]
        params = {"session_id": session, "route_review": draft["digest"]}
        view = await client.get("/api/planning/route-design/ide", params=params)
        assert view.status_code == 200, view.text
        native = view.json()
        assert native["ide_edit"]["actions"] == actions and "authored_graph" not in native
        assert native["ide_edit"]["base_graph_id"] == GRAPH
        assert native["ide_edit"]["graph"]["version"] == "0.2.0"
        assert native["ide_edit"]["graph"]["transitions"]["bo"] == "guardian"
        assert len(native["ide_edit"]["actions"]) == len(native["ide_edit"]["action_bindings"]) == 18
        assert any(edge["condition"] == "guardian_decision:stop" for edge in native["ide_edit"]["graph"]["edges"])
        assert (await client.get("/api/graphs/" + GRAPH)).json() == baseline
        assert (await client.get("/api/planning/route-design/ide",
                                 params={**params,"session_id":"foreign"})).status_code == 409
        reopened = MainController(controller._deps)
        reopened._state.mode = controller._state.mode
        reopened.restore_live_research(session)
        monkeypatch.setattr(main, "controller", reopened)
        persisted = await client.get("/api/planning/route-design/ide", params=params)
        assert persisted.status_code == 200 and persisted.json() == native
        assert not controller._run_task and not controller._planning_handoff_task
        assert not controller._state.run_metadata.get("runtime_approvals")
        assert not reopened._run_task and not reopened._planning_handoff_task
        assert not reopened._state.run_metadata.get("runtime_approvals")

        if capture := os.getenv("AX4LAB_UNIT_CELL_CAPTURE"):
            path = Path(capture)
            path.write_text(json.dumps(native,ensure_ascii=False))
            path.with_name("live-draft.json").write_text(json.dumps(draft,ensure_ascii=False,indent=2))
