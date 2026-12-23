"""Recheck the original Setup receipt for an archived SEA proposal."""
from pathlib import Path

from app.run_recovery import run_directory
from orchestrator.approval_binding import fingerprint
from orchestrator.experimental_setup import SetupStore
from orchestrator.setup_design_space import checked_bo_domain


def ledger_location(controller, session_id):
    """Return a run-relative ledger identity, never a user-supplied or host path."""
    if controller._planning_session_id != session_id:
        raise ValueError("The reviewed catalog Setup planning session changed")
    root = Path(controller._deps.run_root).resolve()
    folder = controller._planning_transcript_path().parent
    direct = run_directory(root, folder.name)
    if folder != direct:
        raise ValueError("The original Setup ledger is outside the run archive")
    return folder.name


def replay_catalog_scope(run_root, memory_root, origin):
    expected = origin.get("catalog_setup")
    if expected is None:
        return None
    directory = run_directory(run_root, origin["catalog_setup_ledger"])

    def read(run_id, proposal_id):
        if run_id != expected["run_id"] or set(expected["revisions"]) != {proposal_id}:
            raise ValueError("The archived catalog Setup scope changed")
        snapshot, proposal = SetupStore.archived_proposal(directory, expected["session_id"], proposal_id)
        domain = checked_bo_domain(snapshot, proposal, run_id, memory_root)
        if (proposal["revision"] != expected["revisions"][proposal_id]
                or fingerprint(domain) != expected["space_sha256"]):
            raise ValueError("The archived catalog Setup approval changed")
        return {"binding": expected, "domain": domain}

    return read
