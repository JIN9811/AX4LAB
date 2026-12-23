import hashlib
import json

import numpy as np
import pytest


def test_design_inputs_and_context(tmp_path):
    from .study import ACTIONS, REFERENCE, contexts, load_context, verify_geometry

    assert ACTIONS[REFERENCE] == (20.0, 1.2)
    assert len(ACTIONS) == len(set(contexts())) == 25
    assert abs(verify_geometry()["wall_fit_mm"] - 1.2) < 0.01
    p = tmp_path / "context.npz"
    np.savez(p, features=np.ones((25, 2048)), prompts=contexts()[::-1], revision="x")
    with pytest.raises(ValueError):
        load_context(p)


def test_no_overlap_and_duplicate_files(tmp_path):
    from .study import measurement, split

    x = np.linspace(0, 36, 721)
    f = tmp_path / "utm.csv"
    f.write_text(
        "Time,Load,Disp,Table\nsec,kgf,mm,mm\n"
        + "".join(f"{d * 30},1,{d},{d}\n" for d in x)
    )
    a = measurement(f, "a", 12)
    assert a["force"][15] == pytest.approx(9.80665)
    f.write_text(f.read_text().replace(",1,", ",1.00,"))
    b = measurement(f, "b", 7)
    with pytest.raises(ValueError, match="duplicate"):
        split([a, b], "a")
    with pytest.raises(ValueError, match="held"):
        split([a], "missing")
    f.write_text(f.read_text().replace("kgf", "lbf"))
    with pytest.raises(ValueError):
        measurement(f, "a", 12)


def test_failed_and_tampered_newton_rejected(tmp_path):
    from .study import audit

    p = tmp_path / "forces.csv"
    p.write_text("test")
    data = {
        "passed": True,
        "eligible_teacher": True,
        "checks": {
            "complete": True,
            "load": True,
            "balance": False,
            "contact": True,
            "quasistatic": True,
        },
        "forces_sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
    }
    report = tmp_path / "audit-revised.json"
    report.write_text(json.dumps(data))
    assert "balance" in audit(tmp_path)["rejected"]
    data["checks"]["balance"] = True
    report.write_text(json.dumps(data))
    p.write_text("changed")
    assert "hash" in audit(tmp_path)["rejected"]


def test_target_no_extrapolation(tmp_path):
    from .study import read_target

    f = tmp_path / "fd.csv"
    for last in ("35,5000", "36,nan", "36,-1", "0,6"):
        f.write_text("displacement_mm,force_N\n0,0\n" + last)
        with pytest.raises(ValueError):
            read_target(f)
    f.write_text("displacement_mm,force_N\n0,0\n36,7200")
    assert read_target(f)[180] == 3600
