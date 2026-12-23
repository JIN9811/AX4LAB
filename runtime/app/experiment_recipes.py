"""Portable, data-only experiment recipes. No Run, tools, files or sessions on the HTTP path."""
import json
from pathlib import Path
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from agents.analysis.research_protocols import REHEARSAL_PROTOCOLS as PROTOCOLS
from experiments.disconnected_lab.sea import MAX_CURVE_ROWS, METRIC
from graphs.recipe_bindings import OPERATIONS, START, execute, installation, operations
from objectives.metric_registry import MetricRegistry
from orchestrator.approval_binding import fingerprint


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Recipe(Strict):
    route: Literal["compression", "transfer", "analysis"]
    operations: list[str] = Field(min_length=2, max_length=12)
    metric: str
    method: str
    unit: str
    height_mm: float = Field(ge=0.001, le=1e5)
    mass_g: float | None = Field(default=None, ge=1e-6, le=1e8)
    axis: Literal["x", "y", "z"]
    direction: Literal["maximize", "minimize"]

    @model_validator(mode="after")
    def validate_contract(self):
        if self.operations != operations(self.route):
            raise ValueError("Sequence differs from the registered handoff contracts")
        method = PROTOCOLS.get(self.metric)
        if (method is None or method.method != self.method or method.unit != self.unit
                or MetricRegistry.default().get(self.metric).unit != self.unit):
            raise ValueError("Metric, protocol and unit must match the installed registry")
        return self


class Document(Strict):
    format: Literal["ax4lab.experiment-recipe.v1"]
    recipe: Recipe
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class Point(Strict):
    displacement_mm: float = Field(ge=0, le=1e7)
    force_N: float = Field(ge=0, le=1e12)


class Rehearsal(Strict):
    recipe: Recipe
    points: list[Point] | None = Field(default=None, min_length=2, max_length=MAX_CURVE_ROWS)


def example(route="compression", metric="peak_force_n"):
    protocol = PROTOCOLS[metric]
    return Recipe(route=route, operations=operations(route), metric=metric, method=protocol.method,
                  unit=protocol.unit, height_mm=20, mass_g=10 if metric == METRIC else None,
                  axis="z", direction="maximize")


def pack(recipe):
    data = {"format": "ax4lab.experiment-recipe.v1", "recipe": recipe.model_dump(mode="json")}
    return {**data, "sha256": fingerprint(data)}


def unpack(data):
    document = Document.model_validate(data)
    if document.sha256 != pack(document.recipe)["sha256"]:
        raise ValueError("Recipe checksum mismatch")
    return document.recipe


def catalog(local):
    registry = MetricRegistry.default()
    return {**local, "execution_enabled": False,
            "protocols": [{"metric": m, "label": registry.get(m).label, "unit": p.unit,
                           "method": p.method, "requires": list(p.requires)} for m, p in PROTOCOLS.items()],
            "examples": {key: example(key).model_dump() for key in START}}


def suggest(report, itinerary, proposed=None):
    """Project only an exact supported single-endpoint itinerary, not free text or authority."""
    if (not report["graph_compiled"] or len(report["metrics"]) != 1
            or any(h not in {"science", "installed_graph", "operation_unbound"} for h in report["holds"])):
        return None
    endpoint = report["metrics"][0]
    protocol = PROTOCOLS.get(endpoint["metric"])
    proposed = proposed or {}
    if (protocol is None or endpoint["unit"] != protocol.unit
            or proposed.get("method") not in (None, protocol.method)
            or proposed.get("stage") not in (None, "analysis")
            or proposed.get("operation") not in (None, "utm_measurement_analysis")):
        return None
    for route in START:
        sequence = operations(route)
        stages = [OPERATIONS[name].stage for name in sequence]
        if report["stage_path"] != ["idle", *stages, "complete"]:
            continue
        steps = [s for s in itinerary if s["stage"] not in {"idle", "complete"}]
        if (len(steps) != len(sequence)
                or any(s["stage"] != OPERATIONS[name].stage or s.get("operation") not in (None, name)
                       for s, name in zip(steps, sequence))):
            return None
        return {"route": route, "metric": endpoint["metric"]}
    return None


def rehearse(recipe, local, *, points=None):
    if points is not None and recipe.route != "analysis":
        raise ValueError("Input points require the analysis-only route")
    issues, checks, selected = [], [], {}
    for name in recipe.operations:
        op = OPERATIONS[name]
        binding = local["bindings"].get(name)
        if not binding:
            issues.append(dict(operation=name, action="Enable the matching owner and stage in Runtime IDE", href="/ide"))
            continue
        checks.append(dict(operation=name, status=binding["availability"], action=op.action, href=op.workspace))
        if name == "utm_compression_cycle" and local.get("equipment"):
            eq = local["equipment"]
            adapter = eq["adapter"]
            count = eq["deployed_skills"]
            if adapter == "unknown":
                status, action = "unknown", "Check the selected UTM profile and skill catalog"
            elif not eq["measurement_contract"]:
                status, action = "unbound", "Select a compression profile with a registered curve provider"
            else:
                status = "configured" if count else "unverified"
                action = f"{adapter} · {count}{'' if eq['complete'] else '+'} deployed skills · verify worker and RAW export"
            checks.append(dict(operation="equipment_profile", status=status, action=action, href=op.workspace))
        selected[name] = {k: v for k, v in binding.items() if k != "availability"}
    if "specimen_mass" in PROTOCOLS[recipe.metric].requires:
        if recipe.mass_g is None:
            issues.append(dict(operation="specimen_mass", action="Enter specimen mass in grams", href=""))
        checks.append(dict(operation="specimen_mass", status="unverified",
                           action="Verify mass source and units", href="/serial"))
    report = dict(status="blocked", issues=issues, trace=[], physical_checks=checks, physical_ready=False,
                  stages={name: binding["stage"] for name, binding in local["bindings"].items()},
                  execution_enabled=False, export=pack(recipe), graph=local["graph"])
    if issues:
        return report
    if points is None:
        points = [{"displacement_mm": recipe.height_mm * i / 4, "force_N": float(100 * i)} for i in range(3)]
        source = "synthetic"
    else:
        if not 2 <= len(points) <= MAX_CURVE_ROWS:
            raise ValueError("Invalid point count")
        points = [Point.model_validate(row).model_dump() for row in points]
        source = "unverified_input"
    result = execute(recipe, selected, points)
    proof = {"recipe": report["export"]["sha256"], "bindings": fingerprint(selected),
             "graph": local["graph_digest"], "points": fingerprint(points), "source": source,
             "measurement": result["measurement"], "trace": result["trace"]}
    return {**report, **result, "status": "rehearsed", "source": source,
            "binding_digest": proof["bindings"], "input_digest": proof["points"],
            "result_digest": fingerprint(proof)}


def register(router, get_controller):
    from fastapi.responses import JSONResponse

    def current():
        try:
            return installation(get_controller())
        except (OSError, KeyError, ValueError, RuntimeError) as exc:
            raise HTTPException(409, "Check the applied graph and owner contracts in Runtime IDE.") from exc

    def reply(data):
        return JSONResponse(data, headers={"Cache-Control": "no-store"})

    @router.get("/api/planning/recipes")
    def list_recipes():
        return reply(catalog(current()))

    @router.post("/api/planning/recipes/import")
    def restore(document: Document):
        try:
            recipe = unpack(document)
        except ValueError as exc:
            raise HTTPException(409, "Recipe checksum mismatch. Export it again.") from exc
        return reply({"recipe": recipe.model_dump(), "execution_enabled": False})

    @router.post("/api/planning/recipes/rehearse")
    def check(request: Rehearsal):
        try:
            return reply(rehearse(request.recipe, current(), points=request.points))
        except ValueError as exc:
            raise HTTPException(422, "Check route and zero-based loading data through 50% height.") from exc


def main():
    import argparse
    parser = argparse.ArgumentParser(description="Check a recipe offline without invoking equipment or a model")
    parser.add_argument("--recipe", type=Path, help="Exported recipe JSON")
    parser.add_argument("--points", type=Path, help="Analysis only: JSON array of displacement_mm, force_N")
    parser.add_argument("--route", choices=START)
    parser.add_argument("--metric", choices=PROTOCOLS)
    parser.add_argument("--export", action="store_true", help="Print only the portable recipe")
    args = parser.parse_args()
    if args.recipe and (args.route or args.metric):
        parser.error("Do not override a sealed recipe")
    try:
        recipe = unpack(json.loads(args.recipe.read_text(encoding="utf-8"))) if args.recipe else example(
            args.route or "compression", args.metric or "peak_force_n")
        points = None
        if args.points:
            points = json.loads(args.points.read_text(encoding="utf-8"))
            if not isinstance(points, list):
                parser.error("Use a JSON array of loading points")
        result = rehearse(recipe, installation(), points=points)
    except (ValueError, OSError, KeyError) as exc:
        parser.error(str(exc))
    print(json.dumps(result["export"] if args.export else result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "rehearsed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
