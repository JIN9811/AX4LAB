"""Keep a campaign's approved geometry bound to one run, candidate and final STL."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from .engine import canonical_json
from .jobs import contained
from . import tool_adapter
from .catalog import DesignCatalog


RECEIPT = "campaign_receipt.json"
TOKEN = "campaign_receipt_sha256"
CANDIDATE = "candidate_receipt_sha256"


def _campaign_request(payload, catalog):
    """Campaign policy belongs to this request, separate from the numerical provider.

    Route or publishing changes must not invalidate existing provider receipts.
    The provider still validates and fingerprints the entire effective request.
    """
    policy = payload.get("boundary_cleanup", False)
    if type(policy) is not bool:
        raise ValueError("boundary_cleanup must be boolean")
    request = tool_adapter._campaign_request(payload, catalog)
    return {**request, "boundary_cleanup": True} if policy else request


def campaign_stl_export(stl, payload, receipt):
    """Bind a downloadable planning specification to the exact Workspace input and STL."""
    from .engine import request_sha256

    catalog = DesignCatalog()
    request = _campaign_request(payload, catalog)
    record = catalog.resolve(request["module_id"], request["geometry_id"], request["provider_version"])
    checks = receipt.get("checks") or {}
    if (receipt.get("schema") != "ax4lab.geometry_receipt.v1" or receipt.get("quality") != "final"
            or receipt.get("ok") is not True or checks.get("ok") is not True
            or checks.get("disconnected_components") != 1 or checks.get("watertight") is not True
            or checks.get("within_envelope") is not True or checks.get("stl_reload") != "passed"
            or checks.get("reject_reasons") or (checks.get("provider_validation") or {}).get("ok") is not True
            or receipt.get("source_files") != record["source_files"]
            or receipt.get("final_geometry_valid") is not True or receipt.get("request") != request
            or receipt.get("request_sha256") != request_sha256(request)
            or receipt.get("source_fingerprint") != record["source_fingerprint"]):
        raise ValueError("Design Workspace receipt does not match the campaign geometry")
    for key in ("run_id", "specimen_id", "candidate_id", "experiment_id"):
        if payload.get(key) and receipt.get("identity", {}).get(key) != payload[key]:
            raise ValueError(f"Design Workspace receipt has a different {key}")
    artifact = receipt["artifacts"]["stl"]
    if (artifact["basename"] != "geometry.stl" or stl.is_symlink() or not stl.is_file()
            or stl.stat().st_size != artifact["size_bytes"]):
        raise ValueError("Campaign STL missing or changed")
    with stl.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if digest != artifact["sha256"] or digest != checks.get("stl_sha256"):
        raise ValueError("Campaign STL differs from the Design Workspace receipt")
    result = {"request": request, "request_sha256": receipt["request_sha256"], "stl_sha256": digest,
              "source_fingerprint": record["source_fingerprint"]}
    if request.get("boundary_cleanup"):
        original = stl.with_name("geometry_original.stl")
        artifact = receipt["artifacts"]["original_stl"]
        if (artifact["basename"] != original.name or original.is_symlink() or not original.is_file()
                or original.stat().st_size != artifact["size_bytes"]):
            raise ValueError("Campaign original STL missing or changed")
        with original.open("rb") as stream:
            input_digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if input_digest != artifact["sha256"]:
            raise ValueError("Campaign original STL differs from the Design Workspace receipt")
        result.update(original_stl_sha256=input_digest, boundary_cleanup=receipt["provider_metadata"]["boundary_cleanup"])
    return result


def write_campaign_gyroid(stl_path, payload):
    """Publish an agreed BO candidate with the same final engine as the Workspace job API."""
    from .engine import generate_geometry

    catalog = DesignCatalog()
    request = _campaign_request(payload, catalog)
    if not request.get("boundary_cleanup"):
        return tool_adapter.write_campaign_gyroid(stl_path, payload)
    identity = {k: payload[k] for k in ("run_id", "experiment_id", "candidate_id", "specimen_id") if payload.get(k)}
    # Keep the historical specimen basename, and publish only after final validation.
    with TemporaryDirectory(prefix=".design-final-", dir=stl_path.parent) as temp:
        output = Path(temp) / "result"
        receipt = generate_geometry(request, output, identity=identity, catalog=catalog)
        if not receipt["final_geometry_valid"]:
            raise ValueError("Design Workspace final validation failed")
        (output / "geometry_original.stl").replace(stl_path.with_name("geometry_original.stl"))
        (output / receipt["artifacts"]["stl"]["basename"]).replace(stl_path)
    return receipt


def is_campaign(spec: dict) -> bool:
    return ("geometry_request" not in spec and spec.get("existing_specimen") is not True
            and spec.get("geometry_type") == "gyroid" and spec.get("gyroid_parameterization") == "wall_cell_v1")


def selected_campaign(state, spec, ctx) -> bool:
    """Use one final mesh for the selected candidate of an admitted planning series."""
    contract = state.run_metadata.get("orchestrator_design_contract") or {}
    boundary = state.run_metadata.get("orchestrator_planning_boundary") or {}
    planning = (contract.get("status") == "ready"
                and str(boundary.get("key", "")).startswith(f"{state.run_id}:planning-design:"))
    direct = getattr(state.mode, "value", state.mode) == "test" and state.run_metadata.get("test_design_preset")
    # A planning test can enter through the Design stage without an interactive
    # Chat boundary. Publish the final mesh here as well, keeping the exact
    # controller point and its cleanup policy. A preview may use other settings.
    cycle = state.loop_count + 1
    ref = f"design-{state.run_id}-c{cycle:03d}"
    point = contract.get("requested_parameters")
    test_point = (
        contract.get("mode") == "test" and contract.get("status") == "ready"
        and contract.get("schema") == "orchestrator_design_contract.v1"
        and contract.get("cycle_index") == cycle and contract.get("contract_id") == ref
        and spec.get("orchestrator_design_contract_ref") == ref
        and isinstance(point, dict) and point == spec.get("requested_parameters")
        and all(k in point and point[k] == spec.get(k) for k in ("cell_size_mm", "wall_thickness_mm"))
    )
    return bool(is_campaign(spec) and getattr(ctx, "paths", None) is not None and (planning or direct or test_point))


def read_candidate(run: Path, payload: dict):
    from utils.agent_artifact_archive import _safe

    folder = contained(run, run / "design_candidates" / _safe(payload["candidate_id"]))
    source = contained(run, folder / "specimen.stl")
    record = contained(run, folder / "geometry_report.json")
    if run.name != payload["run_id"] or not source.is_file() or not record.is_file():
        raise ValueError("Selected campaign candidate is no longer available")
    receipt = json.loads(record.read_bytes()).get("geometry_receipt")
    if not isinstance(receipt, dict) or receipt_digest(receipt) != payload.get(CANDIDATE):
        raise ValueError("Selected Design receipt changed")
    proof = campaign_stl_export(source, payload, receipt)
    return source, receipt, proof


def receipt_digest(receipt: dict) -> str:
    return hashlib.sha256((canonical_json(receipt) + "\n").encode()).hexdigest()


def publish_receipt(folder: Path, payload: dict, receipt: dict) -> str:
    content = (canonical_json(receipt) + "\n").encode()
    digest = hashlib.sha256(content).hexdigest()
    if payload.get(TOKEN, digest) != digest:
        raise ValueError("Fabrication receipt differs from the published Design receipt")
    target = contained(folder, folder / RECEIPT)
    if target.exists():
        if target.read_bytes() != content:
            raise ValueError("Different geometry already published for this specimen")
    else:
        with target.open("xb") as file:
            file.write(content)
    return digest


def adopt_planned_stl(target: Path, payload: dict) -> dict:
    """Accept no input path. Both directories belong to the host's specimen layout."""
    from utils.agent_artifact_archive import _safe

    if not is_campaign(payload):
        raise ValueError("Expected a flat Gyroid campaign")
    for field in ("run_id", "experiment_id", "specimen_id", "candidate_id"):
        if not isinstance(payload.get(field), str):
            raise ValueError(f"Missing campaign {field}")
        _safe(payload[field])
    target = target.absolute()
    if len(target.parents) < 4 or ".." in target.parts:
        raise ValueError("Invalid campaign target")
    run = target.parents[2]
    if (run.name != payload["run_id"]
            or target != run / "specimens" / payload["specimen_id"] / "specimen.stl"):
        raise ValueError("Campaign target does not match the run and specimen")
    contained(run, target)
    if TOKEN not in payload:
        source, receipt, proof = read_candidate(run, payload)
        return _copy_stl(source.parent, target, payload, receipt, proof)
    folder = run / "planning" / payload["specimen_id"]
    if not isinstance(payload.get(TOKEN), str):
        raise ValueError("A campaign receipt digest is required")
    receipt, proof, _ = read_publication(folder, payload)
    return _copy_stl(folder, target, payload, receipt, proof)


def read_publication(folder: Path, payload: dict):
    """Also serve comparison views from the original publication, without writing."""
    source = contained(folder, folder / "specimen.stl")
    document = contained(folder, folder / "experiment_spec.json")
    record = contained(folder, folder / RECEIPT)
    if not all(p.is_file() for p in (source, document, record)):
        raise ValueError("Published campaign artifact missing")
    raw = record.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if payload.get(TOKEN, digest) != digest or payload.get(CANDIDATE, digest) != digest:
        raise ValueError("Published Design receipt changed")
    receipt = json.loads(raw)
    archived = json.loads(document.read_bytes())
    proof = campaign_stl_export(source, payload, receipt)
    if (not isinstance(archived, dict) or not is_campaign(archived)
            or _campaign_request(archived, DesignCatalog()) != proof["request"]
            or archived.get(TOKEN) != digest or archived.get("design_workspace_export") != {**proof, TOKEN: digest}
            or any(key in archived and archived[key] != payload[key] for key in ("run_id", "experiment_id"))
            or archived.get("candidate_id") != payload["candidate_id"]
            or archived.get("specimen_id") != payload["specimen_id"]):
        raise ValueError("Published planning specification changed")
    return receipt, proof, digest


def _copy_stl(folder, target, payload, receipt, proof):
    run = target.parents[2]
    files = ["specimen.stl"]
    if "original_stl_sha256" in proof:
        files.insert(0, "geometry_original.stl")
    # Check the bytes actually copied, prior to publication, including the original
    # boundary mesh. The normal mesh, manufacturing and toolpath gates still run.
    with TemporaryDirectory(prefix=".planned-", dir=target.parent) as temp:
        staging = Path(temp)
        for name in files:
            shutil.copyfile(contained(run, folder / name), staging / name)
        if campaign_stl_export(staging / target.name, payload, receipt) != proof:
            raise ValueError("STL changed during transfer")
        for name in files:
            (staging / name).replace(contained(run, target.parent / name))
    return receipt
