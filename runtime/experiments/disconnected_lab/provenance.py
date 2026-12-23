"""Resolve specimen evidence from approved local artifacts, without executing producers."""
import hashlib
import json
import math
from pathlib import Path

from experiments.schemas import FEAResult
from workspaces.design.profile_reference import profile_reference


UTM_PROGRAM = "utm_compression_start_v1"


def verify_mass_fixture(value, run_id, specimen_id, cycle):
    """Validate an explicitly synthetic CAS window, without contacting the scale.

    The caller supplies the existing cycle identity; zero and one are not
    interchangeable. A fresh channel sample alone is not a specimen mass.
    """
    from device_bridges.serial_communication.modules.cas_mwii_plus.protocol import create_protocol
    from experiments.disconnected_lab.contracts import MassFixture

    raw = value.model_dump() if isinstance(value, MassFixture) else value
    if not isinstance(raw, dict):
        raise ValueError("A corresponding synthetic CAS mass window is required")
    for name in ("tare", "gross"):
        samples = raw.get(name)
        if (not isinstance(samples, list) or not 3 <= len(samples) <= 12
                or any(type(v) not in (int, float) or not math.isfinite(v) or v < 0 for v in samples)):
            raise ValueError("Three to twelve finite nonnegative CAS readings are required")
    reading = MassFixture.model_validate(raw)
    if (reading.run_id, reading.specimen_id, reading.cycle) != (run_id, specimen_id, cycle):
        raise ValueError("CAS run, specimen or cycle differs from the approved scope")
    scale = {"kg": 1.0, "g": 0.001, "mg": 1e-6}[reading.unit]

    def stable(values):
        parser, samples = create_protocol("print_text"), []
        for index, quantity in enumerate(values):
            rows = parser.feed(f"12:00:{index:02d} W: {quantity:.12f} {reading.unit}\n".encode("ascii"))
            if len(rows) != 1 or rows[0].get("valid") is not True:
                raise ValueError("CAS fixture cannot be decoded by the registered parser")
            samples.append(rows[0]["values"]["weight"] * scale)
        if max(samples) - min(samples) > 1e-6:
            raise ValueError("The synthetic CAS repeatability window is unstable")
        return sum(samples) / len(samples)

    tare, gross = stable(reading.tare), stable(reading.gross)
    if not math.isfinite(gross - tare) or gross <= tare:
        raise ValueError("Net specimen mass must be positive and finite")
    return {"instrument": "CAS virtual balance", "tare_kg": tare, "gross_kg": gross, "net_kg": gross - tare,
            "unit": "kg", "stability": "synthetic repeatability window", "span_limit_kg": 1e-6,
            "source": "synthetic_cas", "input": reading.model_dump(), "physical_model_verified": False}


def virtual_utm_checkpoint(result, stage_id):
    expected = {
        "bridge": "windows_pyautogui", "tool": "equipment.pyautogui.run", "program_id": UTM_PROGRAM,
        "sequence_id": stage_id, "mode": "simulator", "status": "verified_complete",
    }
    if (not isinstance(result, dict) or result.get("actuation_performed") is not False
            or any(result.get(key) != value for key, value in expected.items())):
        raise ValueError("No matching UTM simulator completion; reconcile the stage")
    return {**expected, "actuation_performed": False}


def specimen_mass_kg(data, run_id, specimen_id, cycle):
    reading = data["input"]
    kg = data["net_kg"]
    if (data["source"] != "synthetic_cas" or data["unit"] != "kg"
            or type(kg) not in (float, int) or not math.isfinite(kg) or kg <= 0
            or (reading["run_id"], reading["specimen_id"], reading["cycle"]) != (run_id, specimen_id, cycle)):
        raise ValueError("Unbound CAS mass")
    return kg


def artifact_path(run, relative):
    path = Path(relative)
    if path.is_absolute() or ".." in path.parts or not path.parts:
        raise ValueError("Expected a run-relative artifact")
    target = run / path
    if target.resolve() != target or not target.is_file():
        raise ValueError("Missing or indirect run artifact")
    return target


def file_digest(run, relative):
    with artifact_path(run, relative).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def record_bytes(run, relative):
    # Evidence manifests contain references. Large numerical arrays belong in their raw files.
    path = artifact_path(run, relative)
    size = path.stat().st_size
    if size > 2 * 1024 * 1024:
        raise ValueError("Evidence manifest exceeds the offline reader limit")
    with path.open("rb") as stream:
        data = stream.read(size + 1)
    if len(data) != size:
        raise ValueError("Evidence manifest changed while reading")
    return data


def planning_design(run, plan):
    from workspaces.design.engine import request_sha256

    specimen = plan["specimen_id"]
    base = Path("planning") / specimen
    spec = json.loads(record_bytes(run, base / "experiment_spec.json"))
    if not isinstance(spec, dict):
        raise ValueError("Expected the existing planning specification")
    receipt = spec["geometry_receipt"]
    identity = receipt["identity"]
    profile = profile_reference(spec)
    artifact = receipt["artifacts"]["stl"]
    mesh = base / "specimen.stl"
    if (not profile or profile_reference(identity) != profile or
            (identity["run_id"], identity["specimen_id"]) != (plan["run_id"], specimen) or
            identity["experiment_id"] != plan["experiment_id"] or spec["specimen_id"] != specimen or spec["candidate_id"] != identity["candidate_id"] or
            receipt["schema"] != "ax4lab.geometry_receipt.v1" or receipt["quality"] != "final" or
            receipt["ok"] is not True or receipt["final_geometry_valid"] is not True or
            spec["geometry_request"] != receipt["request"] or
            request_sha256(receipt["request"]) != receipt["request_sha256"] or
            artifact_path(run, mesh).stat().st_size != artifact["size_bytes"] or
            file_digest(run, mesh) != artifact["sha256"]):
        raise ValueError("Planning archive and final geometry receipt disagree")
    design = {**profile, "candidate_id": identity["candidate_id"], "request_sha256": receipt["request_sha256"],
            "stl_sha256": artifact["sha256"]}
    from workspaces.design.planning_archive import SEAL
    if SEAL in spec:
        from orchestrator.approval_binding import fingerprint
        from utils.vision_cycle_runtime import cycle_receipt_path, verified_cycle_receipt
        seal = spec[SEAL]
        cycle_index = seal["cycle"]
        if type(cycle_index) is not int or cycle_index != plan["cycle"]:
            raise ValueError("Published design is from a different approval cycle")
        path = cycle_receipt_path(run, cycle_index)
        request = seal["vision_request"]
        if request["run_id"] != plan["run_id"] or request["cycle"] != cycle_index:
            raise ValueError("Vision preparation belongs to a different design cycle")
        try:
            verified = verified_cycle_receipt(path, seal["approval_id"], request)
        except RuntimeError as exc:
            raise ValueError("Design vision preparation requires reconciliation") from exc
        if fingerprint(verified) != seal["vision_receipt_sha256"]:
            raise ValueError("The approved vision receipt changed")
        design["publication_sha256"] = fingerprint(seal)
    return design


def fem_evidence(run, relative, specimen, design):
    if not design or Path(relative).suffix != ".json":
        raise ValueError("Expected an explicit FEA result and an approved design")
    raw = record_bytes(run, relative)
    payload = json.loads(raw)
    if not isinstance(payload, dict) or payload.get("schema") != "fea_result.v1":
        raise ValueError("Missing native FEA result schema")
    record = FEAResult.model_validate(payload)
    provenance = record.provenance
    source = provenance.get("source")
    if (record.specimen_id != specimen or provenance.get("run_id") != run.name or
            not record.sim_id or not record.job_id or provenance.get("design") != design or
            profile_reference(provenance["design"]) != profile_reference(design) or
            provenance.get("fidelity") != "fem" or source not in {"synthetic_fem", "recorded_fem"}):
        raise ValueError("FEA result does not belong to this specimen, design revision and source")
    solver = record.solver_meta
    if source == "synthetic_fem" and solver.get("kind") != "synthetic":
        raise ValueError("Synthetic FEA fixture must declare a synthetic solver")
    if source == "recorded_fem" and (solver.get("kind") != "solver" or not solver.get("solver") or not solver.get("version")):
        raise ValueError("Recorded FEA result needs a named versioned solver")
    hashes = provenance.get("artifact_sha256", {})
    if not isinstance(hashes, dict):
        raise ValueError("Expected FEA artifact digests")
    refs = {}
    for field in ("inp_uri", "dat_uri", "frd_uri", "field_asset_uri", "curve_asset_uri"):
        path = getattr(record, field)
        if path:
            sha = file_digest(run, path)
            if sha != hashes.get(field):
                raise ValueError("FEA artifact does not match its recorded bytes")
            refs[field] = {"path": path, "sha256": sha}
    if not (refs.keys() - {"inp_uri"}) or refs.keys() != hashes.keys():
        raise ValueError("Expected a hash-verified FEA output")
    return {"record": relative, "record_sha256": hashlib.sha256(raw).hexdigest(),
            "sim_id": record.sim_id, "job_id": record.job_id, "source": source,
            "fidelity": "fem", "solver": {key: solver[key] for key in ("kind", "solver", "version") if key in solver},
            "artifacts": refs}
