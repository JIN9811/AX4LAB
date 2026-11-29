"""Read candidate-bound recording capabilities without creating jobs or invoking device transports."""
import hashlib
import json
import time
from pathlib import Path
from typing import Literal

from pydantic import Field

from app.research_decision import Contract, Sha
from app.research_measurements import PRODUCERS
from app.scientific_preflight import balance_snapshot, compression_snapshot
from experiments.disconnected_lab import sea
from experiments.disconnected_lab.contracts import Name, digest
from experiments.disconnected_lab.provenance import fem_evidence, planning_design, record_bytes
from tools.repository_layout.sandbox import require_boundary


def snapshot(owner, run, plan, source, balance_profile_id):
    require_boundary()
    design = planning_design(run, plan)
    if design != plan["design"]:
        raise ValueError("The owner's archived candidate or STL changed")
    candidate = {"request_sha256":design["request_sha256"], "stl_sha256":design["stl_sha256"],
                 "profile":design["design_profile_id"], "revision":design["design_profile_revision"]}
    context = plan["sea"]
    if source == "fem":
        pin = plan["fem"]
        ref = fem_evidence(run, pin["record"], plan["specimen_id"], design)
        if ref["record_sha256"] != pin["record_sha256"] or ref["source"] != "synthetic_fem":
            raise ValueError("Only the pinned synthetic result can supply recording readiness")
        mass, curve, _ = sea.fem_inputs(run, ref, context, design)
        sea.loading_work(sea.source_curve(run, curve, "fem"), context["interval_mm"][1])
        proof = {"fem.review_result":digest([ref, mass, curve])}
        return candidate, proof, None

    from app import main
    from device_bridges.printer_fleet.bridge import PrinterDeviceBridgeManager

    printer = PrinterDeviceBridgeManager.from_devices_config({}, repo_root=run).config.profile("bambulab_x2d_lab_01")
    if not printer.enabled or printer.provider != "bambulab_x2d":
        raise ValueError("The X2D recording profile is unavailable")
    from experiments.disconnected_lab.adapters import PACKAGE
    from experiments.disconnected_lab.b601_model import planning_model
    _, _, model_identity = planning_model(PACKAGE)
    if not model_identity["mesh_hashes"]:
        raise ValueError("No resolved meshes for the B601 recording adapter")
    balance = balance_snapshot(main.existing_serial_owner(), balance_profile_id)
    balance_offer = PRODUCERS["specimen_mass"].resolve(owner, "test")
    press = PRODUCERS["compression_curve"].resolve(owner, "test")
    press_state = compression_snapshot(main._equipment_profile_state(press["binding"]), press)
    proof = {"x2d.prepare":digest(printer.redacted()),
             "b601.transfer":digest([model_identity["urdf_sha256"], model_identity["srdf_sha256"], model_identity["mesh_hashes"]]),
             "cas.mass":digest([balance_offer, balance]), "qm100te.compression":digest([press, press_state])}
    return candidate, proof, balance["expires_at"]


def readback(owner, run, plan, source, profile, prior=None):
    candidate, proof, expires = snapshot(owner, run, plan, source, profile)
    graph = owner._active_graph_config()
    from agents.core.orchestrator.capabilities import OwnerCatalog
    from app.sea_research_decision import operation_owners

    catalog = OwnerCatalog(owner._deps.agent_registry, graph, graph_root=owner._active_graph_module_root()).snapshot()
    bindings = catalog.bindings()
    contracts = {}
    for op in proof:
        name = operation_owners()[op]
        active = [r for r in bindings if r["owner"] == name and r["role"] == "stage_dispatch"
                  and r["executable"] and r["contract_status"] == "known"]
        if len(active) != 1 or not catalog.registered(name):
            raise ValueError("Missing or ambiguous owner for " + op)
        contracts[op] = digest(active[0])
    now = time.time()
    if prior is None:
        at = now
        until = min(now + 120, expires) if expires is not None else now + 120
    else:
        at, until = prior["observed_at"], prior["expires_at"]
        if not at <= now < until or (expires is not None and expires < until):
            raise ValueError("Candidate readiness expired; review again")
    result = {"candidate":candidate, "operations":proof, "contracts":contracts, "source":source,
              "observed_at":at, "expires_at":until, "mode":"recording_only", "run_id":plan["run_id"],
              "specimen_id":plan["specimen_id"],"objective_hash":plan["sea"]["objective_hash"]}
    if prior is not None and "candidate" in prior and result != prior:
        raise ValueError("Candidate, capability binding or owner evidence changed")
    return result


class CandidateSelection(Contract):
    parent_run: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
    run_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
    specimen_id: Name
    source: Literal["fem", "utm"]
    objective_hash: Sha
    request_sha256: Sha
    fem_record: str | None = Field(default=None, min_length=1, max_length=256)
    balance_profile_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")


def candidate_state(owner, selection, prior=None):
    from app.run_recovery import run_directory
    from app.sea_followup import objective_service
    from orchestrator.state import Mode
    require_boundary()
    if owner._state.mode != Mode.TEST or owner._state.run_id != selection.parent_run:
        raise ValueError("Candidate preflight requires the active disconnected test campaign")
    if ((selection.source == "fem") != bool(selection.fem_record)
            or (selection.source == "utm") != bool(selection.balance_profile_id)):
        raise ValueError("Source selection does not match its owner")
    run = run_directory(owner._deps.run_root, selection.run_id)
    spec = json.loads(record_bytes(run, Path("planning") / selection.specimen_id / "experiment_spec.json"))
    from workspaces.design.planning_archive import SEAL
    ident = spec["geometry_receipt"]["identity"]
    plan = {"run_id":selection.run_id, "specimen_id":selection.specimen_id,"experiment_id":ident["experiment_id"], "cycle":spec[SEAL]["cycle"]}
    plan["design"] = planning_design(run, plan)
    if plan["design"]["request_sha256"] != selection.request_sha256:
        raise ValueError("Recorded Design does not match the selected candidate")
    service = objective_service(owner)
    compiled = service.compiled_for_run(selection.run_id)
    if selection.objective_hash != compiled.objective_hash or service.compiled_for_run(selection.parent_run).objective_hash != compiled.objective_hash:
        raise ValueError("Campaign and candidate objectives differ")
    plan["sea"] = sea.reviewed_context(run, plan, compiled, check_mesh=True)
    if selection.fem_record:
        ref = fem_evidence(run, selection.fem_record, selection.specimen_id, plan["design"])
        plan["fem"] = {key:ref[key] for key in ("record", "record_sha256")}
    return readback(owner, run, plan, selection.source, selection.balance_profile_id, prior)


def publish_candidate(owner, selection, profile_id):
    from app.live_lab_review import require_safe_handoff
    from app.sea_research_decision import operation_owners
    require_safe_handoff(owner._state, "bo")
    press = PRODUCERS["compression_curve"].resolve(owner, "test")
    if press["binding"] != profile_id:
        raise ValueError("Wrong equipment profile for candidate preflight")
    reports = owner._state.run_metadata.setdefault("availability_reports", {})
    selected = selection.model_dump()
    # Never replace a policy hold, a busy owner or a report published by a different workflow.
    proof = candidate_state(owner, selection)
    placements = []
    owners = operation_owners()
    offers = (PRODUCERS["specimen_mass"].resolve(owner, "test"), press) if selection.source == "utm" else ()
    offer_digests = {offer["operation"]: digest(offer) for offer in offers}
    for op in proof["operations"]:
        actor = owners[op]
        target = reports.setdefault(actor, {})
        old = target.get(op)
        if old is not None and (old.get("candidate_selection") is None or old.get("status") != "ready"):
            raise ValueError("Another scoped owner report must be reconciled")
        row = {"owner":actor,"capability":op,"run_id":selection.parent_run,"cycle":owner._state.loop_count,
               "source":"recording_only","mode":"test","status":"ready","request_sha256":selection.request_sha256,
               "contract_sha256":proof["contracts"][op],"observed_at":proof["observed_at"],"expires_at":proof["expires_at"],
               "evidence_refs":[proof["operations"][op]],"candidate_selection":selected,"candidate_snapshot_sha256":digest(proof)}
        if op in offer_digests:
            row["offer_sha256"] = offer_digests[op]
        placements.append((target, op, row))
    for target, op, row in placements:
        target[op] = row
    return {"status":"ready_for_recorded_candidate","candidate":proof["candidate"],"source":selection.source,
            "expires_at":proof["expires_at"],"operations":proof["operations"]}
