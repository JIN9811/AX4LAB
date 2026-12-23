"""Local numerical artifacts only. No printer, UTM or robot transport."""

import json
import sys
from pathlib import Path

import numpy as np

from .study import ACTIONS, PROTOCOL, REFERENCE, design, digest, save


def fractions(reference):
    """Estimate the finite crop's solid fraction, not an infinite-cell ratio."""
    from scipy.stats import qmc

    points = qmc.Sobol(3, scramble=True, seed=3612).random_base2(18).T * 50 - 25
    levels = {}
    phi = []
    for c, w in ACTIONS:
        if c not in levels:
            x, y, z = points * (2 * np.pi / c)
            levels[c] = np.abs(
                np.sin(x) * np.cos(y) + np.sin(y) * np.cos(z) + np.sin(z) * np.cos(x)
            )
        threshold = 1.5 * np.sin(2 * np.pi * w / (np.sqrt(3) * c))
        phi.append(float(np.mean(levels[c] <= threshold)))
    if abs(phi[REFERENCE] - reference) > 0.005:
        raise ValueError("Geometry mismatch with reference STL")
    phi[REFERENCE] = reference
    return np.asarray(phi)


def propose(checkpoint, ax4lab, output):
    from .loop import fresh, restore

    engine, _target, meta = restore(checkpoint)
    repo = Path(ax4lab).resolve(strict=True)
    sys.path.insert(0, str(repo))
    from mcp_tools import mesh_quality, tpms_geometry, wall_thickness
    from utils import gyroid_contract

    modules = (tpms_geometry, mesh_quality, wall_thickness, gyroid_contract)
    if any(not Path(m.__file__).resolve().is_relative_to(repo) for m in modules):
        raise ValueError("AX4LAB import path mismatch")
    picked = json.loads((checkpoint / "policy.json").read_text())["ranked"][0]
    idx = picked["index"]
    params = design(idx)
    gyroid_contract.validate_candidate(params)
    with fresh(output) as tmp:
        stl = tmp / "candidate.stl"
        shape = tpms_geometry.write_smooth_gyroid_stl(
            stl_path=stl,
            name="ax4lab_candidate",
            specimen_size_mm=PROTOCOL["specimen_size_mm"],
            relative_density=float(engine.phi[idx]),
            **params,
        )
        if not shape:
            raise RuntimeError("AX4LAB geometry dependencies missing")
        checks = shape["serialized_mesh_cleanup"]["final_validation"]
        if not checks["ok"] or shape["stl_sha256"] != digest(stl):
            raise ValueError("Mesh failed serialization")
        phi = checks["volume_mm3"] / 50**3
        if abs(engine.phi[idx] - phi) > 0.005:
            raise ValueError("CAD volume differs from design features")
        wall = wall_thickness.inspect_wall_thickness(stl, minimum_mm=0.4)
        if wall["status"] != "pass":
            raise ValueError(f"AX4LAB wall inspection failed: {wall}")
        save(tmp / "mesh_check.json", {"shape": shape, "wall": wall})
        proposal = {
            "parent_sha256": meta["parent_sha256"],
            "index": idx,
            "parameters": params,
            "status": "offline_candidate",
            "hardware_action": None,
            "protocol": PROTOCOL,
            "stl_sha256": digest(stl),
            "mesh_fraction": phi,
            "mesh_check_sha256": digest(tmp / "mesh_check.json"),
            "generator_sources": {m.__name__: digest(m.__file__) for m in modules},
            "prediction": picked,
        }
        save(tmp / "proposal.json", proposal)
    return proposal


def binding(folder, parent_sha):
    data = json.loads((folder / "proposal.json").read_text())
    i = data["index"]
    if (
        data["parent_sha256"] != parent_sha
        or data["protocol"] != PROTOCOL
        or type(i) is not int
        or i not in range(len(ACTIONS))
        or data["parameters"] != design(i)
        or data["status"] != "offline_candidate"
        or data["stl_sha256"] != digest(folder / "candidate.stl")
    ):
        raise ValueError("Trial binding mismatch")
    return i


def episode(action, target, force):
    # A single design decision with a terminal response. Drop d=0 as for training.
    goal = target[None, 1:].astype(np.float32)
    response = force[None, 1:].astype(np.float32)
    error = (goal - response) * 0.001
    avg = (error[:, 1:] + error[:, :-1]).mean(1) / 2
    reward = -((error**2).mean(1) + 0.25 * avg**2)
    return {
        "actions": np.asarray([action], dtype=np.float32),
        "obs": {"goal_N": goal},
        "next_obs": {"response_N": response},
        "rewards": reward,
        "dones": np.ones(1, dtype=bool),
    }
