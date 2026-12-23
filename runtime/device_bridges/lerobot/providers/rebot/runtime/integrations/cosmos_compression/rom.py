"""One-dimensional effective crush law. Not an FEA or a fracture predictor."""

import numpy as np
from scipy.optimize import least_squares

NAMES = (
    "E_eff_MPa",
    "yield_eff_MPa",
    "residual_fraction",
    "decay_strain",
    "densification_strain",
    "densification_gain",
    "seating_mm",
)
LOW = np.array([10.0, 0.25, 0.08, 0.004, 0.18, 0.01, 0.0])
HIGH = np.array([1100.0, 18.0, 1.5, 0.3, 0.70, 12.0, 2.0])


def prior(phi):
    # Open-cell scaling hypotheses. Coefficients fixed without reading machine files.
    # Literature prior for yield and densification: Polymers 16,1175 Tab. 2/3.
    return np.array(
        [3200 * phi**2, 3.49 * (phi / 0.2) ** 1.5, 0.7, 0.08, 0.371, 1.0, 0.0]
    )


def constitutive(d, theta, xp=np):
    E, sy, residual, decay, onset, gain, toe = theta
    eps = xp.clip((d - toe) / 50.0, 0.0, 1.0)
    ratio = E * eps / sy
    elastic_yield = ratio / (1 + ratio**6) ** (1 / 6)
    crush = xp.clip(eps - sy / E, 0.0, 1.0)
    plateau = residual + (1 - residual) * xp.exp(-crush / decay)
    dens = xp.clip((eps - onset) / (1 - onset), 0.0, 1.0) ** 2
    sigma = sy * (elastic_yield * plateau + gain * dens)
    return sigma * 2500.0, crush, dens


def force(d, theta):
    d = np.asarray(d)
    if not np.isfinite(d).all() or np.any((d < 0) | (d > 36)):
        raise ValueError("Outside the 0 to 36 mm study")
    return constitutive(d, theta)[0]


def observed_grid(d, f):
    if (
        d[0] > 0.011
        or d[-1] < 36 - 1e-8
        or not (np.diff(d) > 0).all()
        or not np.isfinite([d, f]).all()
    ):
        raise ValueError("Incomplete or invalid measurement")
    grid = np.linspace(0.0, 36.0, 361)
    grid = grid[grid >= d[0]]
    return grid, np.interp(grid, d, f)


def identify(curves, initial):
    samples = [observed_grid(*curve) for curve in curves]
    if not samples:
        raise ValueError("No training input")

    def residual(x):
        data = [(force(d, x) - f) / 1000 for d, f in samples]
        # Absolute kN errors, with weak regularization in dimensionless parameter units.
        reg = 0.07 * (x - initial) / np.maximum(initial, 0.25)
        return np.concatenate([*data, reg])

    fit = least_squares(
        residual,
        initial,
        bounds=(LOW, HIGH),
        x_scale="jac",
        max_nfev=1000,
        ftol=1.0e-10,
        gtol=1.0e-10,
    )
    if not fit.success:
        raise RuntimeError(fit.message)
    j = fit.jac[: -len(initial)] * (HIGH - LOW)
    return fit.x, {
        "nfev": fit.nfev,
        "scaled_condition": float(np.linalg.cond(j)),
        "active_bounds": fit.active_mask.tolist(),
        "training_trials": len(samples),
    }


def rollout(v, d, theta):
    # Explicit kinematic proxy, no prediction of local cracking or strut self-contact.
    # Top/bottom constrained exactly. Plastic bulge is a visualization hypothesis.
    f, crush, dens = constitutive(d, theta)
    z = np.clip(v[:, 2] / 0.05, 0.0, 1.0)
    result = np.empty((len(d), len(v), 3), np.float32)
    for i, travel in enumerate(d):
        bulge = 0.36 * f[i] / (2500 * theta[0]) + 0.075 * crush[i] + 0.15 * dens[i]
        u = z - 0.085 * crush[i] * np.sin(2 * np.pi * z)
        result[i, :, 2] = u * (0.05 - travel * 0.001)
        result[i, :, :2] = v[:, :2] * (1 + bulge * np.sin(np.pi * z) ** 2)[:, None]
    return result


def integrate(x, y):
    return float(((y[:-1] + y[1:]) * 0.5 * np.diff(x)).sum() / 1000)


def summary(x, y):
    slope = (x >= 0.2) & (x <= 0.8)
    plateau = (x >= 10) & (x <= 25)
    energy = np.cumsum(np.diff(x) * (y[1:] + y[:-1]) * 0.5)
    efficiency = energy / np.maximum(y[1:], 1.0)
    return {
        "peak_N": float(y.max()),
        "peak_at_mm": float(x[np.argmax(y)]),
        "slope_N_mm": float(np.polyfit(x[slope], y[slope], 1)[0]),
        "plateau_N": float(y[plateau].mean()),
        "work_J": integrate(x, y),
        "max_absorption_efficiency_mm": float(x[1:][np.argmax(efficiency)]),
        "at_20_N": float(np.interp(20.0, x, y)),
        "at_36_N": float(y[-1]),
    }


def evaluate(x, y, d, f):
    if (
        x[0] != 0
        or abs(x[-1] - 36) > 1.0e-8
        or not (np.diff(x) > 0).all()
        or not np.isfinite([x, y]).all()
    ):
        raise ValueError("No extrapolation or incomplete forecasts")
    if (
        d[0] > 0.1
        or d[-1] < 36
        or not (np.diff(d) > 0).all()
        or not np.isfinite([d, f]).all()
    ):
        raise ValueError("Insufficient measured coverage")
    mask = (x >= d[0]) & (x <= d[-1])
    g = x[mask]
    actual = np.interp(g, d, f)
    delta = y[mask] - actual
    rmse = float(np.sqrt(np.mean(delta**2)))
    return {
        "interval_mm": [float(g[0]), float(g[-1])],
        "rmse_N": rmse,
        "nrmse": rmse / float(np.ptp(actual)) if np.ptp(actual) > 0 else None,
        "mae_N": float(np.mean(abs(delta))),
        "predicted": summary(g, y[mask]),
        "measured": summary(g, actual),
        "synchronized_RGBD_error": None,
    }
