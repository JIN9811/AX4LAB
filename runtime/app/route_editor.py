"""Read and reconstruct the sealed graph edit without modifying the runtime graph store."""
from fastapi import HTTPException
from app import planning_recovery
from graphs import review_catalog
from graphs.agent_edits import materialize
from orchestrator.approval_binding import graph_config_digest


def native_document(controller, configs, graph_id, program):
    base = configs.get(graph_id)
    if base is None:
        raise ValueError("The requested graph template is not installed.")
    return materialize(base, program, catalog=configs, agent_names=controller._deps.agent_registry.names(),
                       module_ids=review_catalog.module_ids(controller._paths.runtime_root / "graphs/modules"))


def editor_view(controller, session_id, route_review):
    from app.route_authoring import environment_digest, inventory, verify_draft
    from app.route_conversation import current

    if controller._planning_session_id is None:
        controller.restore_live_research(session_id)
    if (session_id != controller._planning_session_id or not planning_recovery._idle_for_research(controller)):
        raise HTTPException(409, "This editor review is outside the current idle planning session.")
    activity = getattr(controller, "_route_design_activity", None)
    scope = (controller._state.run_id, session_id)
    if activity and activity[0] == scope:
        if route_review == "pending":
            return 202, {"status": activity[1], "session_id": session_id}
        raise HTTPException(409, "A new route revision is being prepared.")
    draft = current(controller._planning_pending_request())
    if draft is None or not draft.get("ide_edit"):
        if route_review == "pending":
            return 202, {"status": "waiting", "session_id": session_id}
        raise HTTPException(409, "This plan has no current agent-authored editor actions.")
    try:
        verify_draft(draft)
        if ((draft["run_id"], draft["session_id"]) != scope
                or route_review not in ("pending", draft["digest"])):
            raise ValueError("This route review has been superseded or belongs to another session.")
        configs, environment, _ = inventory(controller)
        edit = draft["ide_edit"]
        selected_study = (draft.get("study_reference") or {}).get("study_id")
        if (draft["environment"] != environment_digest(environment, selected_study)
                or controller._setup_store().revision() != draft["setup_revision"]
                or edit["base_graph_id"] not in configs or graph_config_digest(configs[edit["base_graph_id"]]) != edit["base_digest"]):
            raise ValueError("The graph, setup or capabilities changed. Request a revised plan in Live.")
        program = {"title": edit["title"], "actions": edit["actions"]}
        document = native_document(controller, configs, edit["base_graph_id"], program)
        if document["graph_digest"] != edit["graph_digest"]:
            raise ValueError("The installed graph contracts no longer reproduce this draft.")
    except (ValueError, KeyError, TypeError, RuntimeError) as exc:
        raise HTTPException(409, str(exc)[:300]) from None
    document.update(title=edit["title"], model=edit.get("model"))
    return 200, {"draft_digest": draft["digest"], "revision": draft["revision"], "session_id": session_id,
                 "stale": False, "ide_edit": document}
