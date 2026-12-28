"""One-step knowledge gradient for a finite set of design coordinates."""
from decimal import Decimal
from math import isfinite, pi, sqrt

import numpy as np

# The joint posterior spans both sources. 64 widths bound its dense double
# covariance to 128 KiB and each 48-point quadrature to 3,072 target values.
MAX_WIDTHS = 64


def observation_cost(costs, source, *, decimal_prices=False):
    if source == "fem":
        return costs["fem"]
    if source == "utm":
        if decimal_prices:
            return float(Decimal(str(costs["fabrication"])) + Decimal(str(costs["utm"])))
        return costs["fabrication"] + costs["utm"]
    raise ValueError("Unknown information source")


def choose(widths, observations, costs, budget, *, noise_sd=None, scale=1.0, unit="mpa"):
    """Rank information sources by gain on UTM per cost, in the declared outcome unit."""
    import torch
    from botorch.models import SingleTaskGP
    from gpytorch.kernels import LinearKernel, RBFKernel, ScaleKernel

    x = np.asarray(widths, dtype=float)
    if not 2 <= len(x) <= MAX_WIDTHS or not np.isfinite(x).all() or len(set(x)) != len(x):
        raise ValueError("Distinct finite geometry widths required")
    if not isfinite(budget) or budget < 0 or any(
            not isfinite(costs[k]) or costs[k] <= 0 for k in ('utm', 'fabrication', 'fem')):
        raise ValueError("Invalid budget or stage cost")
    if unit == "mpa" and noise_sd is None:
        noise_sd = {"utm": .05, "fem": .12}
    if (unit not in {"mpa", "j_per_g", "metric"} or not isfinite(scale) or scale <= 0
            or not noise_sd or any(not isfinite(noise_sd[s]) or noise_sd[s] <= 0 for s in ("utm", "fem"))):
        raise ValueError("Positive prior scale and source standard deviations are required")
    x = (x - x.min()) / np.ptp(x)
    seen = {(i, s): y for i, s, y in observations}
    if len(seen) != len(observations) or any(s not in ('fem', 'utm') or not 0 <= i < len(x)
            or not isfinite(y) for (i, s), y in seen.items()):
        raise ValueError("Invalid or duplicate source observation")
    pairs = [i for i in range(len(x)) if (i, 'utm') in seen and (i, 'fem') in seen]
    scarce = len(pairs) < 2
    # A positive shared-process prior is inappropriate for persistent reversed rankings.
    correlation = None
    if len(pairs) >= 3:
        utm, fem = ([seen[i, source] for i in pairs] for source in ("utm", "fem"))
        if np.ptp(utm) > 0 and np.ptp(fem) > 0:
            correlation = float(np.corrcoef(utm, fem)[0, 1])
    guard = scarce or (correlation is not None and correlation <= 0)

    bias = float(np.mean([seen[i, 'fem'] - seen[i, 'utm'] for i in pairs])) if not guard else 0.
    training = [(i, s, y) for i, s, y in observations if not guard or s == 'utm']
    if not training:
        raise ValueError("An initial UTM anchor is required")
    if unit == "j_per_g" and len(pairs) == 2:
        left, right = pairs
        rankings = [np.sign(seen[right, s] - seen[left, s]) for s in ("utm", "fem")]
        if rankings[0] == 0 or rankings[0] != rankings[1]:
            raise ValueError("Two paired anchors need concordant source rankings for SEA transfer")
    designs = [(i,s) for s in ('utm','fem') for i in range(len(x))]
    def features(points):
        return torch.tensor([[x[i], float(s == 'fem')] for i,s in points], dtype=torch.double)
    # FEM = target process + offset + smooth source discrepancy. Width is normalized,
    # source is a categorical indicator; the discrepancy vanishes on every UTM row.
    common = ScaleKernel(RBFKernel(active_dims=(0,)))
    discrepancy = ScaleKernel(RBFKernel(active_dims=(0,))) * LinearKernel(active_dims=(1,))
    common.base_kernel.lengthscale = .32
    discrepancy.kernels[0].base_kernel.lengthscale = .32
    # Scale the prior, observations and likelihood together. Report predictions in the original unit.
    noise = {s: sd / scale for s, sd in noise_sd.items()}
    declared_noise = unit in {"j_per_g", "metric"}
    if declared_noise:
        from gpytorch.settings import min_fixed_noise
        # A silently clamped training variance would disagree with the prospective observation.
        lower, upper = sqrt(min_fixed_noise.value(torch.double)), sqrt(np.finfo(float).max)
        if any(not lower <= sd <= upper for sd in noise.values()):
            name = "SEA" if unit == "j_per_g" else "metric"
            raise ValueError(f"Declared {name} noise is outside the fixed-noise model range at this prior scale")
    train_y = np.array([(y - (bias if s == 'fem' else 0.)) / scale for _,s,y in training])
    center = train_y.mean()
    if unit == "metric" and not np.isfinite(train_y - center).all():
        raise ValueError("Nonfinite observations at the declared scale")
    def column(values):
        return torch.as_tensor(values, dtype=torch.double).reshape(-1, 1)
    with torch.no_grad():
        gp = SingleTaskGP(features([(i,s) for i,s,_ in training]), column(train_y-center),
                          train_Yvar=column([noise[s]**2 for _,s,_ in training]),
                          covar_module=common + discrepancy, outcome_transform=None)
        posterior = gp.posterior(features(designs))
        means = posterior.mean.flatten().numpy()[:len(x)] + center
        cov = posterior.mvn.covariance_matrix.numpy()
    if declared_noise and (not np.isfinite(means * scale).all() or not np.isfinite(cov).all()):
        name = "SEA" if unit == "j_per_g" else "metric"
        raise ValueError(f"The {name} posterior is nonfinite at this prior scale")
    # Catalog studies carry the outcome unit in the metric record. Keep legacy keys intact.
    suffix = "" if unit == "metric" else f"_{unit}"
    nodes, weights = np.polynomial.hermite.hermgauss(48)
    scores = []
    for j,(i,s) in enumerate(designs):
        cost = observation_cost(costs, s, decimal_prices=declared_noise)
        if (i,s) in seen or cost > budget or (guard and s == 'fem'):
            continue
        gains = cov[:len(x),j] / sqrt(cov[j,j] + noise[s]**2)
        fantasy_max = (means[:,None] + gains[:,None]*nodes*sqrt(2)).max(axis=0)
        kg = max(0., float(weights @ fantasy_max / sqrt(pi) - means.max()))
        gain = kg * scale
        scores.append({"index": i, "source": s, "cost": cost, f"gain{suffix}": gain, "score": gain/cost})
    # Prioritize a matched UTM anchor while cross-source transfer is disabled.
    matched = [r for r in scores if (r['index'], 'fem') in seen]
    eligible = matched if scarce and matched else scores
    return dict(next=max(eligible, key=lambda r:r['score'], default=None),
                recommendation=int(means.argmax()), target_source='utm',
                source_correlation=correlation, paired_designs=len(pairs), overlap_guard=guard,
                **{f"target_means{suffix}": (means*scale).tolist(),
                   f"target_sd{suffix}": (np.sqrt(np.maximum(0.,np.diag(cov)[:len(x)]))*scale).tolist(),
                   f"fem_offset{suffix}": bias},
                scores=scores, stop=None if eligible else ('budget' if budget < min(observation_cost(costs, source, decimal_prices=declared_noise) for source in ('utm', 'fem')) else 'no_eligible_action'))
