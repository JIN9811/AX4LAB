"""Single-source LLAMBO proposals for the BO Workspace, without an evaluator."""
from __future__ import annotations

import asyncio
import json
import math
from statistics import NormalDist, mean, stdev
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from learning.bo_parameter_space import BOParameterSpace


Label = Annotated[str, StringConstraints(min_length=1, max_length=80, strip_whitespace=True)]
Number = Annotated[float, Field(allow_inf_nan=False, ge=-1e100, le=1e100)]
Scalar = bool | int | Number | Label
Parameters = Annotated[dict[Label, Scalar], Field(min_length=1, max_length=8)]
Domain = Annotated[list[Scalar], Field(min_length=1, max_length=16)]
POOL_SIZE = 4
DRAWS = 3


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Channel(Record):
    metric: Label
    unit: Label
    source: Label


class Observation(Channel):
    parameters: Parameters
    score: Number


class Study(Channel):
    provider: Literal["vllm", "openai"]
    description: Annotated[str, Field(max_length=500)] = ""
    direction: Literal["maximize", "minimize"]
    budget: int = Field(ge=1, le=25)
    parameter_space: Annotated[dict[Label, Domain], Field(min_length=1, max_length=8)]
    observations: Annotated[list[Observation], Field(max_length=24)]

    @model_validator(mode="after")
    def validate_scope(self):
        for name, values in self.parameter_space.items():
            if len({json.dumps(v, allow_nan=False) for v in values}) != len(values):
                raise ValueError(f"Repeated domain value for {name}")
            if all(type(v) in (int, float) for v in values):
                if any(abs(v) > 1e100 for v in values) or len(set(values)) != len(values):
                    raise ValueError(f"Invalid numeric domain for {name}")
            elif len({type(v) for v in values}) > 1:
                raise ValueError(f"Mixed types in domain for {name}")
        space = BOParameterSpace.from_mapping(self.parameter_space)
        for row in self.observations:
            if (row.metric, row.unit, row.source) != (self.metric, self.unit, self.source):
                raise ValueError("Each observation must have the study metric, unit and source")
            _coordinates(space, row.parameters, active_only=False)
        return self


def _coordinates(space, fields, *, active_only):
    dimensions = space.active_dimensions if active_only else space.dimensions
    if not isinstance(fields, dict) or set(fields) != {d.name for d in dimensions}:
        raise ValueError("Unexpected or missing candidate fields")
    for d in dimensions:
        value = fields[d.name]
        if d.kind == "continuous":
            if type(value) not in (float, int) or not d.values[0] <= value <= d.values[1]:
                raise ValueError(f"Outside numeric bounds for {d.name}")
        elif not any(value == v and (type(value) is type(v) or
                     type(value) in (int, float) and type(v) in (int, float)) for v in d.values):
            raise ValueError(f"Outside the declared choices for {d.name}")
    return {**space.fixed_parameters, **fields}


async def _ask(ctx, study, packet, receipts):
    from agents.base_agent import primary_model_backend

    prompt = json.dumps(packet, allow_nan=False, ensure_ascii=False, separators=(",", ":"))
    if len(prompt.encode()) > 24576:
        raise ValueError("Study exceeds the proposal prompt budget")
    with primary_model_backend(study.provider):
        response = await ctx.complete("bo_llambo", prompt, owner="bo_agent", timeout_s=30)
    delivery = response.raw.get("ax4lab_delivery", {})
    if delivery.get("provider") != study.provider or response.raw.get("mock") or not delivery.get("model"):
        raise ValueError("The selected provider did not return a model receipt")
    if receipts and any(delivery[key] != receipts[0][key] for key in ("endpoint", "model")):
        raise ValueError("Model changed during the proposal")
    receipts.append(delivery)
    if len(response.text.encode()) > 12000:
        raise ValueError("Oversized LLAMBO response")
    return json.loads(response.text, object_pairs_hook=_unique_fields)


def _unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate model response field")
    return fields


def _expected_improvement(values, best, sign):
    predicted = mean(values)
    spread = stdev(values)
    gain = sign * (predicted - best)
    if spread == 0:
        return max(0.0, gain)
    normal = NormalDist()
    z = gain / spread
    if abs(z) > 38:
        return max(0.0, gain)
    return max(0.0, gain * normal.cdf(z) + spread * normal.pdf(z))


def _candidate_pool(answer, space, seen):
    if not isinstance(answer, dict) or set(answer) != {"candidates"}:
        raise ValueError("Expected a candidate list")
    candidates = answer["candidates"]
    if not isinstance(candidates, list) or not 1 <= len(candidates) <= POOL_SIZE:
        raise ValueError("Expected one to four candidates")
    pool = []
    for candidate in candidates:
        point = _coordinates(space, candidate, active_only=True)
        key = space.signature(point)
        if key in seen:
            raise ValueError("A candidate repeats an observation or proposal")
        seen.add(key)
        pool.append(point)
    return pool


def _prediction_draw(answer, size):
    if not isinstance(answer, dict) or set(answer) != {"predictions"}:
        raise ValueError("Expected candidate-indexed predictions")
    rows = answer["predictions"]
    if not isinstance(rows, list) or len(rows) != size:
        raise ValueError("Missing candidate predictions")
    values = {}
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"index", "score"}:
            raise ValueError("Unexpected prediction fields")
        index, value = row["index"], row["score"]
        if type(index) is not int or not 0 <= index < size or index in values:
            raise ValueError("Invalid or repeated prediction index")
        if type(value) not in (int, float) or not abs(value) <= 1e100:
            raise ValueError("A finite objective prediction is required")
        values[index] = value
    return [values[i] for i in range(size)]


async def propose(study: Study, ctx):
    space = BOParameterSpace.from_mapping(study.parameter_space)
    seen = {space.signature(row.parameters) for row in study.observations}
    receipts = []
    trace = {
        "strategy": "llambo", "provider": study.provider, "metric": study.metric,
        "unit": study.unit, "source": study.source, "observations_used": len(study.observations),
        "evaluations_performed": 0, "evidence_basis": "operator_supplied", "receipts": receipts,
    }
    if len(study.observations) >= study.budget:
        return {**trace, "status": "stopped", "reason": "Observation budget exhausted"}
    active = space.active_dimensions
    if not space.continuous_dimension_count and len(seen) >= math.prod(len(d.values) for d in active):
        return {**trace, "status": "stopped", "reason": "Every declared design has been observed"}
    if not active:
        return {**trace, "status": "proposal", "phase": "fixed_design", "next": space.fixed_parameters}

    sign = 1 if study.direction == "maximize" else -1
    scores = [row.score for row in study.observations]
    rows = [{"parameters": {d.name: row.parameters[d.name] for d in active}, "score": row.score}
            for row in study.observations]
    packet = {
        "metric": study.metric, "unit": study.unit, "source": study.source,
        "description": study.description, "direction": study.direction,
        "active_domain": {d.name: {"kind": d.kind, "values": d.values} for d in active},
        "fixed": space.fixed_parameters, "observations": rows,
    }
    best = (max(scores) if sign == 1 else min(scores)) if scores else None
    target = best + sign * 0.1 * (max(scores) - min(scores)) if scores else None
    sample = {
        **packet, "phase": "sample_candidates" if scores else "warmstart", "target": target,
        "instruction": 'Suggest up to four distinct unobserved designs in preference order. '
                       'Use every active field and no other fields. Output {"candidates":[{...}]}.',
    }
    async with asyncio.timeout(90):
        answer = await _ask(ctx, study, sample, receipts)
        pool = _candidate_pool(answer, space, seen)
        if not scores:
            return {**trace, "status": "proposal", "phase": "warmstart", "next": pool[0]}
        draws = []
        for draw in range(DRAWS):
            # Permute examples without changing candidate indices across draws.
            offset = draw % len(rows)
            query = {
                **packet, "phase": "predict", "observations": rows[offset:] + rows[:offset],
                "candidates": answer["candidates"],
                "instruction": 'Predict each objective score in the stated unit. Use each zero-based index '
                               'once. Output {"predictions":[{"index":0,"score":number}, ...]}.',
            }
            draws.append(_prediction_draw(await _ask(ctx, study, query, receipts), len(pool)))
    ranking = [
        {"parameters": point, "prediction_mean": mean(values), "prediction_sd": stdev(values),
         "expected_improvement": _expected_improvement(values, best, sign)}
        for point, values in zip(pool, zip(*draws))
    ]
    ranking.sort(key=lambda row: (row["expected_improvement"], sign * row["prediction_mean"]), reverse=True)
    return {**trace, "status": "proposal", "phase": "acquisition", "next": ranking[0]["parameters"],
            "best_observed": best, "sampling_target": target, "ranking": ranking}
