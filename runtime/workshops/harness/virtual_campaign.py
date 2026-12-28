"""Execute the teaching campaign with AX4LAB's installed Design, graph, optimizer and reports."""

from __future__ import annotations

import hashlib
import math
from pathlib import Path
from uuid import uuid4

from app.experiment_recipes import example, installation
from experiments.benchmark import run_benchmark
from experiments.disconnected_lab.adapters import weigh_fixture
from experiments.disconnected_lab.contracts import MassFixture
from experiments.disconnected_lab.sea import METRIC
from graphs.recipe_bindings import execute
from learning.bo_parameter_space import BOParameterSpace
from objectives.compiler import compile_objective
from objectives.evaluator import evaluate_objective
from objectives.metric_registry import MetricRegistry
from objectives.schemas import ObjectiveSpec
from reporting import reproduce
from reporting.bundle import write_study
from utils.utm_csv import parse_utm_csv_bytes
from workspaces.design.domains import DomainRegistry
from workspaces.design.engine import generate_geometry

# Only the design variables and a teaching response vary. Axis and size come from Design.
SPACES = {
    "gyroid": {"cell_size_mm": [6.0, 10.0], "wall_thickness_mm": [0.8, 1.2]},
    "airless_straight": {"spoke_thickness_mm": [2.2, 3.2], "endpoint_offset_deg": [0.0, 5.0]},
}


def teaching_curve(parameters, bounds, height_mm, mass_g):
    """A deterministic classroom response, without a fitted material model or solver."""
    x, y = [(parameters[k] - lo) / (hi - lo) for k, (lo, hi) in bounds.items()]
    gain = 0.55 + math.exp(-(((x - 0.26) / 0.42) ** 2) - ((y - 0.36) / 0.47) ** 2)
    lines = ["time_s,force_N,displacement_mm"]
    for i in range(61):
        strain = i / 100
        load = (1 - math.exp(-25 * strain)) + 12 * strain**4
        force = 200 * gain * load * mass_g / height_mm
        lines.append(f"{i},{force:.9f},{height_mm * strain:.9f}")
    return ("\n".join(lines) + "\n").encode("ascii")


def allocate(profile, lanes, ready, release):
    """Print queued designs concurrently. One transfer and test occupy the shared station."""
    side = min(lanes, key=lambda key: (max(lanes[key], release), lanes[key]))
    start = max(lanes[side], release)
    finish = start + profile.print_minutes
    pickup = max(ready, finish)
    lanes[side] = pickup + profile.transfer_minutes
    return {
        "side": side,
        "printer": profile.printers[side],
        "scale": profile.scale,
        "utm": profile.utm,
        "print_start_min": start,
        "print_end_min": finish,
        "pickup_min": pickup,
        "test_start_min": lanes[side],
        "test_end_min": lanes[side] + profile.test_minutes,
    }


def _trial(
    profile, registry, domain, owners, objective, root, current, parameters, phase, sources, meshes
):
    cycle = len(current["trials"]) + 1
    sid = f"sample-{cycle:03}"
    folder = root / sid
    request = {
        "module_id": domain["module_id"],
        "geometry_id": profile.domain,
        "provider_version": domain["provider_version"],
        "parameters": parameters,
        "quality": "preview" if profile.domain == "gyroid" else "final",
        "resolution": 48,
    }
    if profile.domain == "gyroid":
        request.update(
            specimen_size_mm=[20.0] * 3,
            boundary_cleanup=True,
            resolution=72,
            parameters={
                **parameters,
                "skin_thickness_mm": 0.8,
                "top_cap_enabled": True,
                "bottom_cap_enabled": True,
            },
        )
    receipt = generate_geometry(
        request, folder, identity={"specimen_id": sid}, catalog=registry.catalog
    )
    sizes = receipt["request"]["specimen_size_mm"]
    axis = domain["simulation"]["loading_axis"]
    height = sizes["xyz".index(axis)]
    # Each CAS adapter fixture represents a new single-specimen measurement.
    run = current["run_id"] + "-" + sid
    gross = 2.0 + round(receipt["volume_mm3"] * 0.00124, 4)
    weighing = MassFixture(
        run_id=run, specimen_id=sid, cycle=1, unit="g", tare=[2.0] * 3, gross=[gross] * 3
    )
    mass = round(weigh_fixture(weighing, run, sid)["net_kg"] * 1000, 4)
    raw = teaching_curve(parameters, SPACES[profile.domain], height, mass)
    samples, probe = parse_utm_csv_bytes(raw)
    if not probe["ok"]:
        raise ValueError(probe["message"])
    points = [{k: p[k] for k in ("displacement_mm", "force_N")} for p in samples]
    recipe = example("transfer", METRIC).model_copy(
        update={"height_mm": height, "mass_g": mass, "axis": axis}
    )
    graph = execute(recipe, owners["bindings"], points)
    result = evaluate_objective(
        objective, {METRIC: graph["measurement"]["value"]}, observation_id=sid, fidelity="synthetic"
    )
    from agents.analysis.loading_curve import curve_through_displacement, integrate_loading_work_mj

    clipped, _ = curve_through_displacement(points, height / 2)
    energy = round(integrate_loading_work_mj(clipped), 6)
    metrics = {
        "metric": "specific_energy_absorption_J_per_g",
        "unit": "J/g",
        "score": round(result.score, 9),
        "mass_g": mass,
        "mass_source": "classroom_volume",
        "energy_absorption_limit_mm": height / 2,
        "energy_absorption_50pct_mJ": energy,
        "specific_energy_absorption_J_per_g": round(result.raw_value, 9),
        "full_curve_peak_force_N": round(max(p["force_N"] for p in points), 6),
        "csv_sha256": probe["sha256"],
    }
    files = {}
    for role, name, data in (
        ("raw", "compression.csv", raw),
        ("metrics", "metrics.json", reproduce.encode(metrics)),
    ):
        path = folder / name
        path.write_bytes(data)
        files[role] = f"inputs/{role}/{hashlib.sha256(data).hexdigest()}{path.suffix}"
        sources[files[role]] = path
    stl = folder / "geometry.stl"
    with stl.open("rb") as mesh:
        digest = hashlib.file_digest(mesh, "sha256").hexdigest()
    if meshes:
        files["mesh"] = f"inputs/mesh/{digest}.stl"
        sources[files["mesh"]] = stl
    return {
        "cycle": cycle,
        "specimen_id": sid,
        "origin": "synthetic",
        "warnings": [],
        "measurement": metrics,
        "inputs": files,
        "columns": {},
        "multipliers": {},
        "encoding": "utf-8",
        "mesh": {"role": "reference", "sha256": digest, "size_bytes": stl.stat().st_size},
        "geometry": {"gauge_length_mm": height},
        "design": {
            "geometry": profile.domain,
            "provider": domain["module_id"],
            "parameters": parameters,
            "settings": {
                "material": "PLA",
                "specimen_size_mm": sizes,
                "loading_axis": axis,
                "test_type": "synthetic compression",
            },
            "recipe": {
                "generation_strategy": phase,
                "request": receipt["request"],
                "request_sha256": receipt["request_sha256"],
            },
        },
        "objective": {"objective_id": METRIC, "direction": "maximize"},
        "stages": graph["trace"],
    }


def run_study(profile, destination, *, meshes=False, progress=None):
    """One independent directory per launch. The controller and device bridges stay offline."""
    registry = DomainRegistry()
    domain = registry.for_spec({"geometry_type": profile.domain})
    if not domain:
        raise ValueError(f"Install the Design package for {profile.domain}.")
    owners = installation()
    objective = compile_objective(
        ObjectiveSpec(
            objective_id="workshop-sea",
            version=1,
            direction="maximize",
            expression={"op": "metric", "metric_id": METRIC},
        ),
        MetricRegistry.default(),
    )
    space = SPACES[profile.domain]
    points = BOParameterSpace.from_mapping(space).lhs_points(profile.lhs, seed=profile.seed)
    run_id = "workshop-" + uuid4().hex[:12]
    root = Path(destination).resolve() / run_id
    root.mkdir(parents=True)
    study = {
        "schema": "ax4lab.study.v1",
        "run_id": run_id,
        "preview_cycle": None,
        "trials": [],
        "workshop": {
            "profile": profile.model_dump(exclude={"base_url", "model", "name"}),
            "domain": registry.reference(domain["module_id"]),
            "graph_sha256": owners["graph_digest"],
            "response": "teaching_curve.v1",
            "density_g_cm3": 1.24,
            "physical_transport": False,
        },
    }
    lanes = dict.fromkeys(profile.printers, 0.0)
    sources = {}

    def evaluate(parameters, phase):
        ready = study["trials"][-1]["schedule"]["test_end_min"] if study["trials"] else 0.0
        trial = _trial(
            profile,
            registry,
            domain,
            owners,
            objective,
            root,
            study,
            parameters,
            phase,
            sources,
            meshes,
        )
        trial["schedule"] = allocate(profile, lanes, ready, 0 if phase == "LHS" else ready)
        study["trials"].append(trial)
        if progress:
            progress(trial)
        return trial["measurement"]["score"]

    prior = [{"parameters": p, "score": evaluate(p, "LHS")} for p in points]
    if profile.bo:

        def propose(request):
            candidate = request["candidate"]
            score = evaluate(candidate["parameters"], "BO")
            return {"ok": True, "candidate_id": candidate["candidate_id"], "objective_score": score}

        divisions = max(5, math.ceil(math.sqrt(profile.lhs + profile.bo)))
        grid = {
            key: [lo + (hi - lo) * i / (divisions - 1) for i in range(divisions)]
            for key, (lo, hi) in space.items()
        }
        result = run_benchmark(
            {
                "parameter_space": grid,
                "prior_evaluations": prior,
                "budget": profile.bo,
                "bo_backend": "lightweight_pool",
                "strategies": ["bo"],
                "seed": profile.seed,
                "acquisition": "expected_improvement",
            },
            evaluator=propose,
        )
        if not result.get("ok") or len(study["trials"]) != profile.lhs + profile.bo:
            raise ValueError(f"Incomplete virtual campaign: {result.get('failure')}")
    with (root / "reproduction.zip").open("xb") as archive:
        report = write_study(study, sources, archive)
    from zipfile import ZipFile

    with ZipFile(root / "reproduction.zip") as archive:
        for file in ("report.html", "report.json", "cycles.csv", "study.json"):
            (root / file).write_bytes(archive.read(file))
    return root, report
