"""Fixed experimental protocol. Forces are N, displacements mm, work J."""

import hashlib
import json
from pathlib import Path

import numpy as np
from integrations.cosmos_compression.compare_fd import read_qm, unique_curve

ACTIONS = [
    (float(c), w) for c in (18, 19, 20, 21, 22) for w in (1.0, 1.1, 1.2, 1.3, 1.4)
]
REFERENCE = ACTIONS.index((20.0, 1.2))
D = np.linspace(0, 36, 361)
REVISION = "6afc1256321c3a8e623d89be3bc5117a1e90f96b"
ASSETS = Path(__file__).resolve().parents[1] / "isaac_sim/assets"
PROTOCOL = {
    "geometry": "gyroid_sheet",
    "material": "PLA",
    "specimen_size_mm": [50] * 3,
    "orientation_deg": 0.0,
    "top_bottom_cap": False,
    "speed_mm_min": 2.0,
    "stroke_mm": 36.0,
    "displacement": "crosshead",
}
MESH_HASH = "d5048d7478b0db9030196053575abb63ca220f1158d8caef7edcdb7b94902402"


def digest(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def save(p, obj):
    p.write_text(json.dumps(obj, indent=2, ensure_ascii=False, allow_nan=False) + "\n")


def design(i):
    c, w = ACTIONS[i]
    return {"cell_size_mm": c, "wall_thickness_mm": w}


def verify_geometry():
    """Invert AX4LAB's centered Gyroid equation on un-decimated interior vertices."""
    p = ASSETS / "gyroid_50mm.npz"
    data = np.load(p)
    v = data["vertices"].astype(float) * 1000
    if not np.allclose(np.ptp(v, axis=0), 50, atol=0.01):
        raise ValueError("Wrong specimen dimensions")
    xyz = v[np.max(np.abs(v), axis=1) < 24][::13].T

    def estimate(c):
        x, y, z = xyz * (2 * np.pi / c)
        level = np.abs(
            np.sin(x) * np.cos(y) + np.sin(y) * np.cos(z) + np.sin(z) * np.cos(x)
        )
        wall = c * np.arcsin(np.median(level) / 1.5) * np.sqrt(3) / (2 * np.pi)
        return float(level.std()), float(c), float(wall)

    scatter, period, wall = min(estimate(c / 20) for c in range(100, 701))
    if scatter > 0.005 or abs(wall - 1.2) > 0.01 or period != 20:
        raise ValueError("Reference STL does not support the assumed parameters")
    tri = v[data["faces"]]
    phi = abs(np.einsum("ij,ij->", tri[:, 0], np.cross(tri[:, 1], tri[:, 2]))) / (
        6 * 50**3
    )
    if not 0.19 < phi < 0.23:
        raise ValueError("Check reference mesh volume")
    meta = json.loads((ASSETS / "gyroid_50mm.json").read_text())
    return {
        "source": meta["source"],
        "stl_sha256": meta["sha256"],
        "asset_sha256": digest(p),
        "cell_fit_mm": period,
        "wall_fit_mm": wall,
        "level_std": scatter,
        "volume_fraction": float(phi),
    }


def contexts():
    return [
        "AX4LAB. Evaluate the compressive response of a 50 mm PLA Gyroid sheet cube. "
        "No caps. Crosshead 2 mm/min, stroke 36 mm. "
        f"Unit cell pitch {c:.1f} mm. Sheet wall thickness {w:.1f} mm. "
        "Consider relative density, buckling, energy absorption and densification."
        for c, w in ACTIONS
    ]


def cache_context(snapshot, output):
    import torch
    from transformers import AutoTokenizer, Cosmos3EdgeForConditionalGeneration

    if snapshot.name != REVISION or output.exists():
        raise ValueError("Check revision and use a new context cache")
    tok = AutoTokenizer.from_pretrained(
        snapshot, local_files_only=True, padding_side="right"
    )
    model, info = Cosmos3EdgeForConditionalGeneration.from_pretrained(
        snapshot,
        local_files_only=True,
        dtype=torch.bfloat16,
        device_map="cuda:0",
        output_loading_info=True,
    )
    if any(info.values()):
        raise RuntimeError(str(info)[:500])
    reasoner = model.eval().model.language_model
    values = []
    with torch.inference_mode():
        for i in range(0, len(ACTIONS), 5):
            batch = tok(contexts()[i : i + 5], padding=True, return_tensors="pt").to(
                "cuda"
            )
            mask = batch.attention_mask
            hidden = reasoner(
                input_ids=batch.input_ids, attention_mask=mask, use_cache=False
            ).last_hidden_state
            values.append(
                ((hidden.float() * mask[:, :, None]).sum(1) / mask.sum(1, keepdim=True))
                .cpu()
                .numpy()
            )
    np.savez(
        output, features=np.concatenate(values), prompts=contexts(), revision=REVISION
    )
    load_context(output)


def load_context(p):
    with np.load(p, allow_pickle=False) as data:
        x = data["features"]
        if (
            data["prompts"].tolist() != contexts()
            or str(data["revision"]) != REVISION
            or x.shape != (len(ACTIONS), 2048)
            or not np.isfinite(x).all()
            or len(np.unique(x, axis=0)) != len(x)
        ):
            raise ValueError("Incompatible Cosmos3-Edge cache")
        return x


def measurement(path, name, index):
    if not name.strip() or index not in range(len(ACTIONS)):
        raise ValueError("Trial name and design ID required")
    d, f, meta = read_qm(path)
    if not 1.98 <= meta["average_crosshead_rate_mm_min"] <= 2.02:
        raise ValueError("Expected 2 mm/min")
    x, y = unique_curve(d, f)
    if x[0] < 0 or x[0] > 0.011 or x[-1] < 36 or np.diff(x).max() > 0.1 + 1e-8:
        raise ValueError("Incomplete 0–36 mm loading branch")
    force = np.interp(D[1:], x, y)
    if force.min() < 0 or force.max() <= 0:
        raise ValueError("Expected positive compression in N")
    return {
        "name": name,
        "index": index,
        "metadata": meta,
        "force": force.tolist(),
        "identity": hashlib.sha256(force.round(6).astype("<f8").tobytes()).hexdigest(),
    }


def validate(rows):
    for field in ("name", "identity"):
        if len({r[field] for r in rows}) != len(rows):
            raise ValueError(f"duplicate trial {field}")


def split(rows, held):
    validate(rows)
    train = [r for r in rows if r["name"] != held]
    if len(train) != len(rows) - 1 or not train:
        raise ValueError("Invalid held-out split")
    return train


def read_target(p):
    with p.open() as f:
        if f.readline().strip() != "displacement_mm,force_N":
            raise ValueError("Expected displacement_mm,force_N")
        a = np.loadtxt(f, delimiter=",", ndmin=2)
    if (
        a.shape[1] != 2
        or not np.isfinite(a).all()
        or (a < 0).any()
        or a[0, 0] != 0
        or a[-1, 0] != 36
        or a[0, 1] != 0
        or not a[:, 1].any()
        or (np.diff(a[:, 0]) <= 0).any()
    ):
        raise ValueError(
            "Target needs a nonnegative loading branch from (0,0) to 36 mm"
        )
    return np.interp(D, *a.T)


def audit(folder):
    p = folder / "audit-revised.json"
    report = json.loads(p.read_text())
    errors = [
        k
        for k in ("complete", "load", "balance", "contact", "quasistatic")
        if report.get("checks", {}).get(k) is not True
    ]
    if report.get("passed") is not True or report.get("eligible_teacher") is not True:
        errors.append("ineligible")
    if report.get("mesh_sha256") != MESH_HASH:
        errors.append("mesh")
    if report.get("forces_sha256") != digest(folder / "forces.csv"):
        errors.append("hash")
    return {"run": folder.name, "report_sha256": digest(p), "rejected": errors}


def teacher(folder):
    from integrations.cosmos_compression.physics_newton import audit as recompute

    result = audit(folder)
    if result["rejected"]:
        return result, None
    curve = np.loadtxt(folder / "forces.csv", delimiter=",", ndmin=2)
    d, top = curve.T[:2]
    if (
        curve.shape[1] != 5
        or not np.isfinite(curve).all()
        or d[0] != 0
        or d[-1] < 36 - 1e-8
        or (np.diff(d) <= 0).any()
        or top.min() < 0
        or top.max() <= 0
    ):
        result["rejected"].append("invalid_curve")
        return result, None
    if not recompute(*curve.T)["passed"]:
        result["rejected"].append("recomputed")
        return result, None
    return result, np.interp(D, d, top)
