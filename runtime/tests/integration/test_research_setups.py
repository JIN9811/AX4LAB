"""Use the Live session and actual SetupStore. No equipment or network."""
from dataclasses import replace
from types import SimpleNamespace
import json

from fastapi.testclient import TestClient
import pytest

from app import main
from app.bootstrap import load_runtime
from app.planning_dialogue import dialogue_for
from orchestrator.state import Mode, Stage

API = "/api/planning/setups"
PLAN = {
    "goal": "에너지 흡수 최대화", "geometry_type": "gyroid", "material": "PLA",
    "specimen_size_mm": [50, 50, 50], "wall_thickness_bounds_mm": [0.8, 1.2],
    "cell_size_bounds_mm": [8, 12], "specimen_count": 8, "initial_design_size": 4,
    "parallel_printers": 2, "requested_trial": {"speed_mm_min": 50, "load_range_kgf": 2000,
                                            "end_displacement_mm": 35},
}
SUPPLIED = {"goal": "압축시험", "existing_specimen": True, "specimen_size_mm": [50, 50, 50]}


@pytest.fixture
def lab(tmp_path, monkeypatch, handoff_no_external):
    paths = replace(main.RUNTIME_PATHS, memory_root=tmp_path / "memory",
                    run_root=tmp_path / "runs", artifact_root=tmp_path / "artifacts",
                    log_root=tmp_path / "logs")
    monkeypatch.setattr(main, "RUNTIME_PATHS", paths)

    def boot():
        controller = load_runtime(paths=paths)
        monkeypatch.setattr(main, "controller", controller)
        controller._state.mode = Mode.LIVE
        controller.planning_snapshot()
        return controller

    owner = boot()
    return SimpleNamespace(owner=owner, boot=boot, client=TestClient(
        main.app, base_url="http://localhost", client=("127.0.0.1", 2222),
        headers={"Origin": "http://localhost"}))


def seed(owner, values):
    dialogue_for(owner)
    for key, value in values.items():
        store = owner._setup_store()
        block = store.ensure_block("conversation.input." + key, "orchestrator_agent", {key: None})["block"]
        store.propose(block["block_id"], block["revision"], {key: value}, key)
    owner._state.run_metadata["runtime_approvals"] = {}


def catalog(client):
    result = client.get(API)
    assert result.status_code == 200, result.text[:500]
    return result.json()


def save(lab, values=PLAN):
    seed(lab.owner, values)
    shown = catalog(lab.client)
    result = lab.client.post(API, json={"name": "Gyroid 50", "scope": shown["scope"]})
    assert result.status_code == 200, result.text[:500]
    return result.json()["setup"]


def load(client, row, **options):
    return client.post(API + "/" + row["id"] + "/load",
                       json={"scope": catalog(client)["scope"], "digest": row["digest"], **options})


@pytest.mark.parametrize("values", [PLAN, SUPPLIED])
def test_reopen_after_restart_reuses_inputs_without_run_state(lab, values):
    row = save(lab, values)
    first = lab.owner
    old_store = first._setup_store().snapshot()
    previous = first._state.run_id
    c = lab.boot()
    assert catalog(lab.client)["setups"] == [row]
    result = load(lab.client, row)
    assert result.status_code == 200, result.text[:500]
    assert result.json()["non_actuating"] is True
    assert not getattr(c, "_experiment_selection", None), "default Live must remain the standard route"
    assert c._state.run_id != previous
    assert c._state.stage == Stage.IDLE and c._state.loop_count == 0
    assert not c._state.current_experiment_spec and not c._state.run_metadata.get("runtime_approvals")
    assert not c._planning_handoff_active() and c._run_task is None
    assert dialogue_for(c).values() == values
    pending = c._planning_pending_request()
    assert pending["purpose"] == "provide_inputs"
    assert pending["request"]["agreed_inputs"] == values
    assert "review" not in pending["request"]
    assert first._setup_store().snapshot() == old_store
    restored = load_runtime(paths=c._paths)
    restored._state.mode = Mode.LIVE
    restored.restore_live_research(None)
    assert dialogue_for(restored).values() == values
    assert restored._planning_pending_request() == pending


def test_inputs_only_reject_stale_and_interleaved_run(lab):
    row = save(lab)
    c = lab.owner
    before = c._state.run_id
    initial_scope = catalog(lab.client)["scope"]
    c._setup_store().ensure_block("conversation.input.layer_height_mm", "orchestrator_agent", {"layer_height_mm": .2})
    assert load(lab.client, row, scope=initial_scope).status_code == 409
    assert load(lab.client, row, digest="0"*64).status_code == 409
    c._state.is_paused = True
    assert load(lab.client, row).status_code == 409
    c._state.is_paused = False
    c._state.stage = Stage.EQUIPMENT
    assert load(lab.client, row).status_code == 409
    assert c._state.run_id == before
    assert dialogue_for(c).values()["layer_height_mm"] == .2
    assert TestClient(main.app).get(API).status_code == 403


def test_clients_cannot_inject_configuration_or_repeat_approval(lab):
    row = save(lab)
    client = lab.client
    assert load(client, row, agreed_inputs={"existing_specimen": True}).status_code == 422
    assert client.post(API, json={"scope": catalog(client)["scope"], "name": "Other",
                                  "confirm_execute": True}).status_code == 422
    c = lab.owner
    c._state.stage = Stage.COMPLETE
    c._state.run_metadata["runtime_approvals"] = {"live": {"status": "approved"}}
    result = load(client, row)
    assert result.status_code == 200, result.text[:200]
    assert "approved" not in json.dumps(c._state.run_metadata.get("runtime_approvals"))
    assert dialogue_for(c).values() == PLAN
    assert len(catalog(client)["setups"]) == 1


def test_explicit_graph_stays_bound_across_restart(lab):
    from app import experiment_library
    lab.owner._experiment_selection = experiment_library.current()
    row = save(lab)
    assert load(lab.client, row).status_code == 200
    c = lab.boot()
    c.restore_live_research(None)
    assert c._experiment_selection == row["experiment"]
    assert c._state.run_metadata["runtime_graph"]["experiment"] == row["experiment"]
    assert dialogue_for(c).values() == PLAN
    c = lab.boot()
    c._experiment_selection = {"id": "stale", "revision": "0"*64}
    from app.planning_recovery import ResearchRecoveryConflict
    with pytest.raises(ResearchRecoveryConflict, match="selected experiment changed"):
        c.restore_live_research(None)
    assert c._experiment_selection["id"] == "stale"


def test_stale_window_cannot_replace_newer_review(lab, monkeypatch):
    old = lab.owner
    row = save(lab)
    assert load(lab.client, row).status_code == 200
    scope = catalog(lab.client)["scope"]
    current = lab.boot()
    current.restore_live_research(None)
    assert load(lab.client, row).status_code == 200
    monkeypatch.setattr(main, "controller", old)
    assert load(lab.client, row, scope=scope).status_code == 409
    restored = lab.boot()
    restored.restore_live_research(None)
    assert restored._planning_session_id == current._planning_session_id


def test_changed_graph_rejected_before_replacing_session(lab, monkeypatch):
    from app import experiment_library
    row = save(lab)
    graph, details = experiment_library.resolve(row["experiment"]["id"])
    monkeypatch.setattr(experiment_library, "resolve", lambda key: (graph, {**details, "revision": "a"*64}))
    initial = lab.owner._planning_session_id
    assert load(lab.client, row).status_code == 409
    assert lab.owner._planning_session_id == initial
    assert dialogue_for(lab.owner).values() == PLAN


def test_no_duplicate_name_or_unreviewed_values(lab):
    first = save(lab)
    scope = catalog(lab.client)["scope"]
    dup = lab.client.post(API, json={"name": "  Gyroid 50  ", "scope": scope})
    assert dup.status_code == 409
    seed(lab.owner, {"force_execution": True})
    rejected = lab.client.post(API, json={"name": "Invalid", "scope": catalog(lab.client)["scope"]})
    assert rejected.status_code == 422
    assert catalog(lab.client)["setups"] == [first]


@pytest.mark.parametrize(("values", "intent", "text"), [
    (PLAN, "change_setup", "시편 총 6개로, LHS 3개로 바꾸고 나머지는 그대로 검토해줘"),
    (SUPPLIED, "confirm_pending", "불러온 조건 그대로 검토해줘"),
    (SUPPLIED, "start_run", "불러온 계획대로 시작해"),
])
def test_chat_rechecks_the_loaded_plan(lab, monkeypatch, values, intent, text):
    row = save(lab, values)
    assert load(lab.client, row).status_code == 200
    controller = lab.boot()
    session = lab.client.get("/api/planning/session").json()
    pending = controller._planning_pending_request()
    assert pending["purpose"] == "provide_inputs"
    old = pending["pending_id"]

    async def classify(*args, **kwargs):
        return {"intent": intent, "pending_id": old, "confidence": 1.0}

    async def model(**kwargs):
        doc = {"action": "review", "language": "ko", "updates": [], "answer": "조건을 검토할까요?"}
        return SimpleNamespace(text=json.dumps(doc), model="fixture", raw={}), "ok"

    monkeypatch.setattr("app.control.dialogue.classify_chat_request", classify)
    monkeypatch.setattr(controller, "_complete_live_planning_prompt", model)
    result = lab.client.post("/api/planning/message", json={"message": text, "experiment": row["experiment"],
                             "session_id": session["planning_session_id"], "expected_pending_id": old})
    assert result.status_code == 200, result.text[:200]
    pending = controller._planning_pending_request()
    assert result.json()["ok"], (result.json().get("message"), getattr(dialogue_for(controller), "last_error", None))
    assert pending["purpose"] == "run_review", (result.json().get("message"), pending["purpose"])
    assert pending["pending_id"] != old
    agreed = pending["request"]["agreed_inputs"]
    revised = {**PLAN, "specimen_count": 6, "initial_design_size": 3} if values == PLAN else SUPPLIED
    assert agreed == revised
    assert catalog(lab.client)["setups"] == [row]
    assert controller._state.stage == Stage.IDLE and not controller._planning_handoff_active()
    assert not controller._state.run_metadata.get("runtime_approvals")
    restored = lab.boot()
    restored.restore_live_research(None)
    assert restored._planning_pending_request() == pending


def test_reading_scope_is_stable_and_saves_only_public_inputs(lab):
    row = save(lab)
    fresh = lab.boot()
    assert load(lab.client, row).status_code == 200
    displayed = catalog(lab.client)
    assert displayed["planning_session_id"] == fresh._planning_session_id
    assert displayed["current"] == PLAN
    for _ in range(2):
        fresh.planning_snapshot()
        assert catalog(lab.client)["scope"] == displayed["scope"]
    stale = lab.boot()
    original = stale._planning_session_id
    shown = catalog(lab.client)
    assert shown["current"] == PLAN
    assert original != stale._planning_session_id == fresh._planning_session_id


def test_incomplete_writes_and_payload_damage_do_not_replace_existing_review(lab, monkeypatch):
    from app import planning_recovery
    import sqlite3
    row = save(lab)
    owner = lab.owner
    assert load(lab.client, row).status_code == 200
    initial = owner._planning_session_id
    scope = catalog(lab.client)["scope"]
    with monkeypatch.context() as patch:
        def fail(*args, **kwargs):
            raise OSError("No space")
        patch.setattr(planning_recovery, "atomic_write_json", fail)
        assert load(lab.client, row).status_code == 409
        assert owner._planning_session_id == initial
    file = owner._paths.memory_root / "private_live_chat" / "setups.sqlite3"
    with sqlite3.connect(file) as db:
        db.execute("UPDATE research_setup SET payload=?", ("{",))
    result = lab.client.post(API + "/" + row["id"] + "/load",
                             json={"scope": scope, "digest": row["digest"]})
    assert result.status_code == 409
    assert owner._planning_session_id == initial
    assert lab.boot()._state.stage == Stage.IDLE


def test_loaded_name_removal_never_deletes_the_run_or_active_inputs(lab):
    row = save(lab)
    assert load(lab.client, row).status_code == 200
    session_id = lab.owner._planning_session_id
    path = API + "/" + row["id"] + "/remove"
    payload = {"scope": catalog(lab.client)["scope"], "digest": row["digest"]}
    assert lab.client.post(path, json={**payload, "digest": "a"*64}).status_code == 409
    assert lab.client.post(path, json=payload).status_code == 200
    assert catalog(lab.client)["setups"] == []
    restored = lab.boot()
    restored.restore_live_research(None)
    assert dialogue_for(restored).values() == PLAN
    assert restored._planning_session_id == session_id


def test_catalog_sequence_survives_load_in_order_including_repeats(lab):
    from tests.unit.test_catalog_series import series
    from workspaces.design.series import pin
    fields = dict(series(), goal="Compare energy absorption", specimen_count=3, parallel_printers=2)
    fields["specimen_series"] = pin(fields, lab.owner._paths.memory_root)["specimen_series"]
    row = save(lab, fields)
    assert load(lab.client, row).status_code == 200
    restored = lab.boot()
    restored.restore_live_research(None)
    values = dialogue_for(restored).values()
    assert values == fields
    assert pin(values, restored._paths.memory_root) == pin(fields, restored._paths.memory_root)
    assert "initial_design_size" not in values


def test_unavailable_printer_cannot_follow_a_saved_name_to_another_station(lab, monkeypatch):
    from app import planning_printer
    def printer(station):
        return SimpleNamespace(enabled=True, verified=True, read_only=False, station=station,
                               label="3DP-20P-425", revision=7)
    profiles = {"left": printer("printer_left")}
    policy = {"policy":"auto", "allowed_profile_ids":["left"]}
    monkeypatch.setattr(planning_printer, "_profiles", lambda owner: (profiles,policy))
    fields = dict(PLAN, parallel_printers=1, requested_printer=planning_printer.spoken(
        lab.owner, "425번 프린터에서 출력")["requested_printer"])
    row = save(lab, fields)
    assert load(lab.client, row).status_code == 200
    sid = lab.owner._planning_session_id
    profiles["left"] = printer("printer_right")
    assert load(lab.client, row).status_code == 409
    assert lab.owner._planning_session_id == sid
    assert dialogue_for(lab.owner).values() == fields


def test_change_utm_requires_explicit_review_under_current_revision(lab):
    from utils.equipment_profiles import EquipmentProfileStore
    from experiments.device_selection import selection
    owner = lab.owner
    row = save(lab)
    root = owner._paths.memory_root
    store = EquipmentProfileStore(root)
    new = store.create("Press B", equipment_module="qm100t")
    store.apply(new.profile_id)
    assert selection(root)["utm"] == new.profile_id
    changed = catalog(lab.client)
    assert changed["experiment"]["revision"] != row["experiment"]["revision"]
    assert load(lab.client, row).status_code == 409
    assert load(lab.client, row, current_revision=row["experiment"]["revision"]).status_code == 409
    updated = load(lab.client, row, current_revision=changed["experiment"]["revision"])
    assert updated.status_code == 200, updated.text[:300]
    assert updated.json()["experiment"] == changed["experiment"]
    assert updated.json()["non_actuating"] is True
    assert selection(root)["utm"] == new.profile_id
    assert catalog(lab.client)["setups"] == [row]
    assert dialogue_for(owner).values() == PLAN
    assert owner._planning_pending_request()["purpose"] == "provide_inputs"
    assert not owner._state.run_metadata.get("runtime_approvals")


def _save_runtime_graph(lab, source="atr_closed_loop", title="Design A"):
    # Follow Runtime IDE's save-as path. Change presentation without changing
    # the stage dispatcher, topology, or any hardware bindings.
    graph = main._load_runtime_graph_config(source)
    rev = main._ide_revision(graph)
    node = next(item for item in graph.nodes if item.id == "design")
    node.label = title
    node.position["x"] += 27
    graph.edges[0].label = "Entry " + title
    result = lab.client.post("/api/experiments", json={
        "source_id": source, "display_name": "Setup graph", "graph": graph.model_dump(mode="json"),
        "expected_graph_digest": rev["graph_digest"], "expected_module_digests": rev["module_digests"],
    })
    assert result.status_code == 200, result.text[:600]
    row = result.json()["experiment"]
    assert not row["holds"] and not row["review_only"]
    return row


def _choose(lab, target):
    from app import experiment_library
    result = lab.client.post("/api/experiments/select", json={
        "graph_id": target["id"], "revision": target["revision"],
        "current": experiment_library.current(), "confirmed": True})
    assert result.status_code == 200, result.text[:600]


def _propose(owner, topic, value):
    block = next(b for b in owner._planning_setup_projection()["blocks"] if b["topic_key"] == topic)
    return owner._setup_store().propose(block["block_id"], block["revision"], {topic: value}, "edit-" + topic)


def test_runtime_ide_revision_and_setup_survive_switch_and_restart(lab):
    from app import experiment_library
    first = _save_runtime_graph(lab)
    _choose(lab, first)
    original = lab.owner._active_graph_config()
    assert original.id == first["id"]
    assert next(n for n in original.nodes if n.id == "design").label == "Design A"
    assert original.edges[0].label == "Entry Design A"
    record = save(lab)
    assert record["experiment"] == experiment_library.reference(first)
    second = _save_runtime_graph(lab, first["id"], "Design B")
    _choose(lab, second)
    assert lab.owner._active_graph_config().id == second["id"] != first["id"]
    response = load(lab.client, record)
    assert response.status_code == 200, response.text[:400]
    assert lab.owner._active_graph_config() == original
    fresh = lab.boot()
    fresh.restore_live_research(None)
    assert fresh._active_graph_config() == original
    assert fresh.planning_snapshot()["state"]["selected_experiment"]["name"] == first["name"] == "Setup graph"
    assert fresh._state.run_metadata["runtime_graph"]["graph_hash"] == first["graph_digest"]
    assert dialogue_for(fresh).values() == PLAN
    assert not fresh._run_task and not fresh._state.run_metadata.get("runtime_approvals")


@pytest.mark.parametrize("with_chat", [False, True])
def test_experimental_setup_owner_values_restore_as_drafts(lab, with_chat):
    from agents.bo.agent import BOAgent
    acquisition = BOAgent.SUPPORTED_ACQUISITIONS[-1]
    owner = lab.owner
    if with_chat:
        seed(owner, PLAN)
    original = _propose(owner, "research.goal", PLAN["goal"])
    _propose(owner, "bo.acquisition", acquisition)
    shown = catalog(lab.client)
    response = lab.client.post(API, json={"name": "Setup blocks", "scope": shown["scope"]})
    assert response.status_code == 200, response.text[:300]
    record = response.json()["setup"]
    response = load(lab.client, record)
    assert response.status_code == 200, response.text[:300]
    c = lab.boot()
    c.restore_live_research(None)
    assert c._planning_session_id != shown["planning_session_id"]
    blocks = {b["topic_key"]: b for b in c._planning_setup_projection()["blocks"]}
    for key, value in (("research.goal", PLAN["goal"]), ("bo.acquisition", acquisition)):
        block = blocks[key]
        assert block["draft_values"] == {key: value}
        assert block["current_draft_proposal_id"] and not block.get("confirmed_proposal_id")
        assert block["current_draft_proposal_id"] != original["proposal_id"]
    assert c._state.active_goal == "" and not c._run_task
    assert not c._capture_pending_setup()[1]


def test_version_only_and_legacy_records_work_without_copying_owner_defaults(lab):
    import sqlite3
    from orchestrator.approval_binding import fingerprint
    client = lab.client
    assert client.post(API, json={"name": "Blank", "scope": catalog(client)["scope"]}).status_code == 422
    choice = _save_runtime_graph(lab)
    _choose(lab, choice)
    row = save(lab, {})
    assert not row["inputs"] and not row["owner_inputs"]
    assert row["graph"]["id"] == choice["id"] and row["graph"]["digest"] == choice["graph_digest"]
    assert row["graph"]["nodes"] == len(lab.owner._active_graph_config().nodes)
    assert row["graph"]["edges"] == len(lab.owner._active_graph_config().edges)
    assert load(client, row).status_code == 200
    assert lab.owner._active_graph_id == choice["id"]
    assert not dialogue_for(lab.owner).values()
    # A library from the previous release has no extra graph/draft summary.
    older = {k: v for k, v in row.items() if k not in ("owner_inputs", "graph", "digest", "review_required")}
    older["inputs"] = PLAN
    with sqlite3.connect(lab.owner._paths.memory_root / "private_live_chat/setups.sqlite3") as db:
        db.execute("UPDATE research_setup SET payload=?, digest=?", (json.dumps(older), fingerprint(older)))
    entry = catalog(client)["setups"][0]
    assert load(client, entry).status_code == 200
    assert dialogue_for(lab.owner).values() == PLAN
    assert lab.owner._active_graph_id == choice["id"]


def test_confirmed_and_discarded_blocks_and_private_settings(lab):
    from agents.bo.agent import BOAgent
    owner = lab.owner
    store = owner._setup_store()
    proposal = _propose(owner, "research.goal", PLAN["goal"])
    store.confirm(proposal["proposal_id"], proposal["block_revision"], "confirm-goal", "next_run")
    discarded = _propose(owner, "bo.acquisition", BOAgent.SUPPORTED_ACQUISITIONS[0])
    store.discard(discarded["proposal_id"], discarded["block_revision"], "discard-acquisition")
    secret = "device-review-private-ticket"
    private = store.ensure_block("settings.local", "bo_agent", {})["block"]
    store.propose(private["block_id"], private["revision"], {"settings.local": secret}, "private")
    domain = {"cell_size_mm": [8, 12], "wall_thickness_mm": [0.8, 1.2]}
    _propose(owner, "bo.parameter_space", domain)
    row = save(lab)
    assert {d["topic"]: d["value"] for d in row["owner_inputs"]} == {
        "research.goal": PLAN["goal"], "bo.parameter_space": domain}
    assert row["review_required"] == ["settings.local"]
    assert secret not in json.dumps(catalog(lab.client))
    assert load(lab.client, row).status_code == 200
    blocks = {b["topic_key"]: b for b in owner._planning_setup_projection()["blocks"]}
    assert "settings.local" not in blocks
    assert blocks["research.goal"]["agreement_status"] == "draft"
    assert blocks["bo.parameter_space"]["draft_values"] == {"bo.parameter_space": domain}
    assert not blocks["bo.acquisition"]["current_draft_proposal_id"]
    assert not owner._capture_pending_setup()[1]


def test_invalid_owner_or_graph_cannot_replace_current_setup(lab, monkeypatch):
    from app import experiment_library, research_setups
    from agents.bo.agent import BOAgent
    _propose(lab.owner, "bo.acquisition", BOAgent.SUPPORTED_ACQUISITIONS[-1])
    row = save(lab)
    before = lab.owner._planning_session_id
    values = lab.owner._setup_store().snapshot()
    graph, details = experiment_library.resolve(row["experiment"]["id"])
    graph.edges[0].label = "edited after save"
    with monkeypatch.context() as patch:
        patch.setattr(experiment_library, "resolve", lambda key: (graph, {**details, "revision": "a"*64}))
        result = load(lab.client, row, current_revision="a"*64)
        assert result.status_code == 409 and "LangGraph" in result.text
    with monkeypatch.context() as patch:
        patch.setattr(research_setups.setup_inputs, "_owner_fields", lambda *a: {})
        assert load(lab.client, row).status_code == 409
    assert before == lab.owner._planning_session_id
    assert values == lab.owner._setup_store().snapshot()
    assert not lab.owner._run_task


@pytest.mark.parametrize(("inputs", "missing"), [
    (PLAN, []), (SUPPLIED, []),
    ({"goal": "Compare specimens", "existing_specimen": True}, ["specimen_size_mm"]),
])
def test_draft_cards_follow_the_agreed_input_contract_without_admitting_a_run(lab, inputs, missing):
    owner = lab.owner
    row = save(lab, inputs)
    assert load(lab.client, row).status_code == 200
    state = owner.planning_snapshot()["state"]
    preview = state["research_draft"]
    assert preview["missing"] == missing
    assert preview["goal"] == inputs["goal"]
    assert preview["stage"] == "provide_inputs"
    assert preview["session_id"] == state["setup"]["session_id"]
    assert preview["setup_revision"] == state["setup"]["revision"]
    assert preview["run_id"] == owner._state.run_id
    assert preview["trial"] == inputs.get("requested_trial", {})
    assert preview["specimen_count"] == inputs.get("specimen_count")
    assert preview["initial_design_size"] == inputs.get("initial_design_size")
    assert preview["existing_specimen"] == inputs.get("existing_specimen", False)
    assert not owner._state.current_experiment_spec and not owner._state.active_goal
    assert not owner._state.run_metadata.get("runtime_approvals")
    assert "research_draft" not in owner._state.run_metadata
    assert not owner._run_task
    fresh = lab.boot()
    fresh.restore_live_research(None)
    assert fresh.planning_snapshot()["state"]["research_draft"] == preview
    fresh._state.stage = Stage.DESIGN
    assert not fresh.planning_snapshot()["state"].get("research_draft")
    fresh._state.stage = Stage.IDLE
    fresh._state.current_experiment_spec = {"specimen_id": "running"}
    assert not fresh.planning_snapshot()["state"].get("research_draft")


def test_no_synthetic_draft_if_setup_is_empty_or_changed(lab):
    assert not lab.owner.planning_snapshot()["state"].get("research_draft")
    row = save(lab)
    assert load(lab.client, row).status_code == 200
    pending = dialogue_for(lab.owner).pending
    pending["request"]["agreed_inputs"]["material"] = "inconsistent snapshot"
    assert not lab.owner.planning_snapshot()["state"].get("research_draft")


@pytest.mark.asyncio
async def test_reset_then_new_review_reopens_under_new_run(lab):
    from app import planning_recovery
    before = lab.owner
    seed(before, PLAN)
    old_folder = before._logger_bundle.run_dir
    old_setup = (old_folder / "experimental_setup.json").read_bytes()
    assert (await before.emergency_reset())["ok"]
    before.prepare_live_gui()
    seed(before, SUPPLIED)
    dialogue = dialogue_for(before)
    dialogue.language = "ko"
    assert planning_recovery.start_turn(dialogue)
    before._record_planning_message({"role": "operator", "content": "새 압축시험 계획"})
    before._record_planning_message({"role": "orchestrator", "content": "계획 초안"})
    planning_recovery.finish_turn(dialogue, consumed=False)

    fresh = lab.boot()
    fresh.restore_live_research(None)
    assert fresh._planning_session_id == before._state.active_session_id
    assert fresh._logger_bundle.run_dir == before._logger_bundle.run_dir != old_folder
    assert fresh._planning_transcript_path().parent == fresh._logger_bundle.run_dir
    assert dialogue_for(fresh).values() == SUPPLIED
    assert (old_folder / "experimental_setup.json").read_bytes() == old_setup
    assert not (old_folder / "planning_sessions").exists()
    assert fresh._run_task is None and not fresh._planning_handoff_active()


@pytest.mark.parametrize(("role", "key"), [
    ("robot", None), ("utm", None), ("utm", "utm_windows_v1"),
])
def test_reapplying_same_device_keeps_saved_graph_revision(lab, monkeypatch, role, key):
    from app.device_selection import Change
    from fastapi import HTTPException
    devices = main.app.state.experiment_devices
    monkeypatch.setattr(devices, "busy", lambda: False)
    monkeypatch.setattr(devices, "paired", lambda profile: True)
    initial = devices.snapshot()
    command = Change(role=role, profile_id=key, revision=initial["revision"], confirmed=True)
    applied = devices.apply(command)
    assert applied["revision"] != initial["revision"]
    saved = save(lab)
    with pytest.raises(HTTPException, match="selection changed"):
        devices.apply(command)
    repeated = devices.apply(command.model_copy(update={"revision": applied["revision"]}))
    assert repeated == applied
    assert catalog(lab.client)["experiment"] == saved["experiment"]
    assert load(lab.client, saved).status_code == 200
    assert not lab.owner._state.run_metadata.get("runtime_approvals")


def test_workspace_press_selection_already_counts_as_explicit(lab, monkeypatch):
    from app.device_selection import Change
    from utils.equipment_profiles import EquipmentProfileStore

    devices = main.app.state.experiment_devices
    monkeypatch.setattr(devices, "busy", lambda: False)
    monkeypatch.setattr(devices, "paired", lambda profile: True)
    EquipmentProfileStore(lab.owner._paths.memory_root).apply("utm_windows_v1")
    current = devices.snapshot()
    request = Change(role="utm", profile_id="utm_windows_v1", revision=current["revision"], confirmed=True)
    assert devices.apply(request) == current
