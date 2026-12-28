"""Local cost estimates on the same unit coordinates as the performance GP.

Cost samples never enter the performance posterior. Each metric uses its own
available evidence. Inverse-quartic smoothing is differentiable at a sample
and has nonzero support across the unit cube, including discrete levels.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from copy import deepcopy

import numpy as np

_FIELDS = {
    "print_s": "print_weight",
    "material_g": "material_weight",
    "failed": "failure_weight",
}


def run_cost_options(state):
    """Only the current run's scheduler can supply costs to an owner decision."""
    schedule = state.run_metadata.get("workcell_schedule") or {}
    settings = schedule.get("optimization") or {}
    if schedule.get("run_id") != state.run_id or settings.get("mode") != "cost_aware":
        return {}
    samples = schedule.get("cost_samples") or []
    if any(row.get("profile") for row in samples):
        # A reviewed series can contain two different designs with the same axis names.
        from experiments.workcell_model import profile
        key = profile(state.current_experiment_spec or {}, state.run_metadata.get("orchestrator_design_contract") or {})
        samples = [s for s in samples if s.get("profile") == key]
    return {"optimization": deepcopy(settings), "cost_samples": deepcopy(samples)}


def _finite(value):
    try:
        return type(value) in (float, int) and math.isfinite(value)
    except OverflowError:
        return False


def cost_options(space, optimization, samples):
    """Project partial evidence to the active space before crossing a worker boundary."""
    if not isinstance(optimization, Mapping) or optimization.get("mode") != "cost_aware":
        return {}
    settings = {"mode": "cost_aware"}
    for key in _FIELDS.values():
        weight = optimization.get(key, 1.0)
        if not _finite(weight) or weight < 0:
            raise ValueError(f"{key} must be finite and nonnegative")
        settings[key] = float(weight)
    rows = []
    for row in samples or ():
        params = row.get("parameters") if isinstance(row, Mapping) else None
        if not isinstance(params, Mapping):
            continue
        request = params.get("geometry_request")
        if isinstance(request, Mapping) and isinstance(request.get("parameters"), Mapping):
            params = request["parameters"]
        try:
            if any(
                (d.kind == "continuous" and not _finite(params.get(d.name)))
                or (type(params.get(d.name)) is bool and not any(type(v) is bool for v in d.values))
                for d in space.active_dimensions
            ):
                continue
            space.encode(params)
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        fields = {
            k: row[k] for k in ("print_s", "material_g") if _finite(row.get(k)) and row[k] > 0
        }
        if isinstance(row.get("failed"), bool):
            fields["failed"] = row["failed"]
        if fields:
            rows.append(
                dict(parameters={d.name: params[d.name] for d in space.active_dimensions}, **fields)
            )
    return {"optimization": settings, "cost_samples": rows}


class CostModel:
    """One estimator for scalar pool scoring and differentiable BoTorch acquisition."""

    def __init__(self, space, optimization, cost_samples, *, array=np.asarray):
        self.space = space
        self.weights = {k: optimization[k] for k in _FIELDS.values()}
        self.counts = {}
        self.terms = {}
        self.active = []
        if not space.active_dimension_count:
            self.counts = dict.fromkeys(_FIELDS, 0)
            return
        for key, weight in _FIELDS.items():
            rows = [
                (space.encode(row["parameters"]), float(row[key]))
                for row in cost_samples
                if key in row
            ]
            self.counts[key] = len(rows)
            if not rows:
                continue
            points, values = zip(*rows)
            # Scale before averaging to avoid overflow and remove dependence on units.
            scale = max(values) or 1.0
            targets = array([v / scale for v in values])
            self.terms[key] = (array(points), targets, scale, targets.mean())
            if self.weights[weight] and len(set(values)) > 1 and len(set(map(tuple, points))) > 1:
                self.active.append(key)

    def predict(self, x):
        """Return the log cost relative to this run and estimates in physical units."""
        estimates = {}
        penalty = 0.0
        for key, (points, targets, scale, reference) in self.terms.items():
            distance_sq = ((x[..., None, :] - points) ** 2).mean(-1)
            kernel = (1 + distance_sq / 0.25**2) ** -2
            mean = (kernel * targets).sum(-1) / kernel.sum(-1)
            estimates["failure_probability" if key == "failed" else key] = mean * scale
            if key not in self.active:
                continue
            # A lower local success rate increases the expected number of attempts.
            if key == "failed":
                ratio = (1 - reference) / (1 - mean)
            else:
                ratio = mean / reference
            ratio = ratio.clip(1e-12, 1e12)
            log_ratio = ratio.log() if hasattr(ratio, "log") else np.log(ratio)
            # Saturate extreme user weights before summation to keep inputs
            # finite, even if two metrics have opposing large penalties.
            penalty = penalty + (self.weights[_FIELDS[key]] * log_ratio).clip(-50.0, 50.0)
        return penalty, estimates

    def report(self, x, performance, adjusted):
        _, estimates = self.predict(x)
        return {
            "mode": "cost_aware",
            "applied": bool(self.active),
            "active_metrics": self.active,
            "sample_counts": self.counts,
            "weights": self.weights,
            "estimates": {k: float(v) for k, v in estimates.items()},
            "performance_acquisition": float(performance),
            "adjusted_acquisition": float(adjusted),
        }

    def score_pool_point(self, parameters, performance):
        """The lightweight benchmark produces nonnegative, non-log utilities."""
        x = np.asarray(self.space.encode(parameters))
        penalty, _ = self.predict(x)
        adjusted = performance * math.exp(max(-50.0, min(50.0, -penalty)))
        return self.report(x, performance, adjusted)


def cost_acquisition(base, costs, acquisition_class, train_y):
    """Apply costs to new coordinates only. The base still owns pending jobs."""
    from botorch.acquisition.acquisition import AcquisitionFunction

    class CostAwareAcquisition(AcquisitionFunction):
        def __init__(self):
            super().__init__(model=base.model)
            self.performance = base
            self._log = base._log
            self.scale = train_y.std().item() or 1.0

        def forward(self, X):
            value = self.performance(X)
            penalty, _ = costs.predict(X.squeeze(-2))
            if self._log:
                return value - penalty
            if acquisition_class in {"ProbabilityOfImprovement", "PosteriorStandardDeviation"}:
                return value * (-penalty).clamp(-50, 50).exp()
            # Mean and UCB are signed. Direct division could reward expensive
            # negative predictions, so apply a penalty in objective units.
            return value - self.scale * penalty

    return CostAwareAcquisition()
