"""Bind the latest offline SEA recommendation to an operator-selected Design draft."""
from threading import RLock

LATEST = "sea_design_proposal"
# The hosted runtime and Design store each have one owner in this process.
_selection = RLock()


def _scope(state):
    return (state.run_id, state.experiment_id, state.active_session_id or state.run_id)


def proposal_identity(scope, packet, condition, anchors, index, source, request_hash):
    from experiments.disconnected_lab.contracts import digest
    return digest({"schema": "ax4lab.sea_design_selection.v1", "scope": scope, "study": packet,
                   "condition": condition, "anchors": anchors, "index": index,
                   "source": source, "candidate_request_sha256": request_hash})


def record_proposal(state, packet, benchmark):
    from experiments.disconnected_lab.sea_study import Study

    with _selection:
        metadata = state.run_metadata
        metadata.pop(LATEST, None)
        if not benchmark.get("ok"):
            return
        # Equivalent numeric spellings must claim the same native profile.
        packet = Study.model_validate(packet).model_dump(mode="json", by_alias=True, exclude_none=True)
        proposal = benchmark["strategies"]["multi_fidelity_bo"]
        choice = proposal["next"]
        key = proposal_identity(_scope(state), packet, proposal["condition"], proposal["anchors"],
                        choice["index"], choice["source"], choice["request_sha256"])
        # Retain only one bounded recipe. Curves, fitted models and score tables stay out of run state.
        metadata[LATEST] = {"sha256": key, "study": packet,
                            "index": choice["index"], "source": choice["source"]}
        proposal["proposal_sha256"] = key


def select_draft(controller, workspace, proposal_sha256):
    from app.live_lab_review import require_safe_handoff
    from experiments.disconnected_lab.sea_study import PARAMETER, admitted_candidates
    from orchestrator.state import Mode
    from workspaces.design.engine import request_sha256
    from workspaces.design.profiles import DesignError

    with _selection, workspace.lock:
        state = controller._state
        receipt = state.run_metadata.get(LATEST)
        if state.mode != Mode.TEST:
            raise DesignError("selection_changed", "Select the latest successful offline SEA proposal")
        scope = _scope(state)
        try:
            require_safe_handoff(state, "design")
            if not isinstance(receipt, dict) or receipt.get("sha256") != proposal_sha256:
                from app.sea_followup import select_continuation
                candidate, lineage = select_continuation(controller, workspace, proposal_sha256)
                require_safe_handoff(state, "design")
                if controller._state is not state or _scope(state) != scope or state.mode != Mode.TEST:
                    raise ValueError("The active run changed during selection")
                return _open_draft(workspace, candidate, lineage)
            objectives = controller._deps.agent_context.tools.resource("objective.service")
            study, condition, anchors, candidates = admitted_candidates(
                receipt["study"], objectives, scope[0], catalog_setup=controller._deps.agent_context.tools.resource("bo.catalog_setup"))
            index, source = receipt["index"], receipt["source"]
            if type(index) is not int or not 0 <= index < len(candidates) or source not in {"fem", "utm"}:
                raise ValueError("Invalid SEA candidate or information source")
            candidate = candidates[index]
            fingerprint = request_sha256(candidate)
            key = proposal_identity(scope, receipt["study"], condition, anchors, index, source, fingerprint)
            if (key != proposal_sha256 or controller._state is not state or _scope(state) != scope
                    or state.mode != Mode.TEST or state.run_metadata.get(LATEST) != receipt):
                raise ValueError("The proposal evidence or active run changed")
            require_safe_handoff(state, "design")
            width = candidate["parameters"][PARAMETER]
            lineage = {"proposal_sha256": key, "objective_hash": study.objective_hash,
                       "provenance": "synthetic", "source": source, "target_source": "utm",
                       "parameter": PARAMETER, "value_mm": width, "request_sha256": fingerprint,
                       "references": [ref.model_dump() for ref in study.references],
                       "origin_scope": list(scope), "study_options": study.model_dump(
                           by_alias=True, mode="json", exclude_none=True, exclude={"references", "objective_hash"})}
            if "catalog_setup" in condition:
                from app.sea_setup_origin import ledger_location
                lineage["catalog_setup"] = condition["catalog_setup"]
                lineage["catalog_setup_ledger"] = ledger_location(controller, condition["catalog_setup"]["session_id"])
            return _open_draft(workspace, candidate, lineage)
        except DesignError:
            raise
        except OSError as exc:
            raise DesignError("evidence_unavailable", "The archived proposal evidence could not be read") from exc
        except (ValueError, KeyError, TypeError, RuntimeError) as exc:
            raise DesignError("selection_changed", f"Cannot open this proposal for review: {exc}") from exc


def _open_draft(workspace, candidate, lineage):
    name = f"SEA review · {lineage['value_mm']:g} mm · {lineage['source'].upper()}"
    return workspace.create_profile({"name": name, "request": candidate}, sea_proposal=lineage)
